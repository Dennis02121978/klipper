# Heizbett-Scan mit dem Messverfahren der RF-Firmware (RF-Repetier scanHeatBed)
#
# RF_HEATBED_SCAN [MODE=0|1|2] [SAVE=1]
#   MODE 0 normal, 1 PLA (Bett 60, Duese 100, 10 min warten, nach dem Scan
#   Duese 210 fuer 10 min und Korrektur am Kalibrierpunkt), 2 ABS (Bett 100,
#   Duese 240).
#
# Jeder Punkt (Werte in ADS1100-Digits, 16 SPS, Gain 2):
#   - Ruhedruck lesen (Mittel aus 3 Werten, Streuung < 15 Digits)
#   - Bett in 0,02-mm-Schritten hoch, bis der Druck Ruhe +-10 verlaesst (Kontakt)
#   - in 0,004-mm-Schritten runter, bis wieder Ruhe +-5
#   - in 0,004-mm-Schritten hoch bis Kontakt
#   - in Einzelschritten runter bis Ruhe +-5 -> dieses Z ist der Wert des Punkts
#   - Bett 0,3 mm absenken, naechster Punkt (Schlangenlinie, X aussen, Y innen)
#   Fehler (Z ausserhalb, Bett zu uneben, Druck nicht konstant) wiederholen den
#   Punkt bis zu 5 Mal: anheben, Y und Z referenzieren, zurueck, Ruhedruck neu.
#
# Raster: ab scan_start alle scan_step mm bis scan_end (Klipper-Koordinaten).
# Das Ergebnis ist das Bettnetz "default" (bilinear, algo direct),
# mit SAVE=1 dauerhaft per SAVE_CONFIG.
# Abbrechen: Zurueck-Taste am Display 1 s halten.
#
# Copyright (C) 2026 Dennis Rupprecht
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, math, collections
import toolhead as toolhead_mod
from . import bed_mesh

Z_START_MM = 1.0          # HEAT_BED_SCAN_Z_START_MM
UP_FAST_MM = 0.02         # HEAT_BED_SCAN_UP_FAST_MM
DOWN_FAST_MM = 0.1        # HEAT_BED_SCAN_DOWN_FAST_MM
UP_SLOW_MM = 0.004        # HEAT_BED_SCAN_UP_SLOW_MM
DOWN_SLOW_MM = 0.004      # HEAT_BED_SCAN_DOWN_SLOW_MM
SLOW_STEP_DELAY = 0.100   # HEAT_BED_SCAN_SLOW_STEP_DELAY_MS
IDLE_DELAY = 0.250        # HEAT_BED_SCAN_IDLE_DELAY_MS
DELAY = 1.000             # HEAT_BED_SCAN_DELAY
CONTACT_DELTA = 10        # HEAT_BED_SCAN_CONTACT_PRESSURE_DELTA
RETRY_DELTA = 5           # HEAT_BED_SCAN_RETRY_PRESSURE_DELTA
IDLE_MIN = -7500          # HEAT_BED_SCAN_IDLE_PRESSURE_MIN
IDLE_MAX = 7500           # HEAT_BED_SCAN_IDLE_PRESSURE_MAX
RETRIES = 5               # HEAT_BED_SCAN_RETRIES
PRESSURE_TOLERANCE = 15   # HEAT_BED_SCAN_PRESSURE_TOLERANCE
PRESSURE_READS = 3        # Werte je Mittelung (bei 16 SPS etwa 190 ms)
WARMUP_S = 600            # PRECISE_HEAT_BED_SCAN_WARMUP_DELAY
CALIBRATION_S = 600       # PRECISE_HEAT_BED_SCAN_CALIBRATION_DELAY
ABORT_HOLD = 1.0          # Zurueck-Taste so lange halten
# Die RF-Firmware setzt jeden Z-Schritt sofort. Klipper plant eine Bewegung aus
# dem Stillstand sonst 0,25 s im Voraus (toolhead BUFFER_TIME_START) und
# wait_moves prueft nur alle 100 ms. Fuer die kurzen Scan-Fahrten: kleinster
# Vorlauf (nach unten begrenzt durch MIN_KIN_TIME 0,1 s), Schritte sofort
# senden und genau bis zum Ende der Bewegung warten.
MOVE_START_TIME = 0.05

# ADS1100: Vollausschlag je Rate (wie ads1100.py)
ADS1100_NORM = {8: 32768., 16: 16384., 32: 8192., 128: 2048.}

R_OK, R_RETRY, R_ABORT = 0, 1, 2


class ScanError(Exception):
    pass


class RFHeatbedScan:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.scan_start = config.getfloatlist('scan_start', count=2)
        self.scan_end = config.getfloatlist('scan_end', count=2)
        self.scan_step = config.getfloat('scan_step', 20., above=0.)
        self.cal_point = config.getfloatlist('calibration_point', None,
                                             count=2)
        self.clearance = config.getfloat('clearance', 0.3, above=0.)
        self.speed = config.getfloat('speed', 80., above=0.)
        self.z_speed = config.getfloat('z_speed', 9., above=0.)
        zcfg = config.getsection('stepper_z')
        pos_min = zcfg.getfloat('position_min', 0.)
        self.z_drive_over = config.getfloat('z_drive_over', max(0., -pos_min),
                                            minval=0.)
        if self.z_drive_over > -pos_min + 1e-6:
            raise config.error("rf_heatbed_scan: z_drive_over darf nicht "
                               "groesser sein als -position_min von stepper_z")
        self.pla = (60, 100, 210)
        self.abs = (100, 100, 240)
        self.probe = None
        self.toolhead = None
        self.back_down = None
        self.printer.register_event_handler('klippy:connect',
                                            self._handle_connect)
        self.printer.register_event_handler('menu_keys:back',
                                            self._handle_back)
        self.gcode.register_command('RF_HEATBED_SCAN', self.cmd_SCAN,
                                    desc=self.cmd_SCAN_help)
        self.status = {'state': 'idle', 'point': 0, 'points': 0}

    def _handle_connect(self):
        self.toolhead = self.printer.lookup_object('toolhead')
        self.probe = self.printer.lookup_object('rf1000_load_cell_probe')
        self.bed_mesh = self.printer.lookup_object('bed_mesh')
        step_dist = None
        for s in self.toolhead.get_kinematics().get_steppers():
            if s.get_name() == 'stepper_z':
                step_dist = s.get_step_dist()
        if step_dist is None:
            raise self.printer.config_error(
                "rf_heatbed_scan: stepper_z nicht gefunden")
        self.spm = 1. / step_dist
        rate = int(round(1. / self.probe._report_time))
        self.norm = getattr(self.probe._mcu_adc, '_norm',
                            ADS1100_NORM.get(rate, 16384.))

    def _handle_back(self, eventtime, state):
        self.back_down = eventtime if state else None

    def get_status(self, eventtime):
        return dict(self.status)

    # ------------------------------------------------------------ Hilfen
    def _mm_steps(self, mm):
        return int(mm * self.spm)          # wie RF Repetier: abgeschnitten

    def _user_abort(self):
        if self.aborted:
            return True
        if (self.back_down is not None
                and self.reactor.monotonic() - self.back_down >= ABORT_HOLD):
            self.reason = "abgebrochen"
            self.aborted = True
        return self.aborted

    def _wait(self, secs):
        end = self.reactor.monotonic() + secs
        while not self._user_abort():
            now = self.reactor.monotonic()
            if now >= end:
                break
            self.reactor.pause(min(end, now + 0.05))

    # Bewegung ohne den ueblichen Vorlauf, kehrt zurueck, wenn sie fertig ist
    def _move(self, coord, speed):
        th = self.toolhead
        th.manual_move(coord, speed)
        prev = toolhead_mod.BUFFER_TIME_START
        toolhead_mod.BUFFER_TIME_START = min(prev, MOVE_START_TIME)
        try:
            end = th.get_last_move_time()
        finally:
            toolhead_mod.BUFFER_TIME_START = prev
        th.flush_step_generation()
        mcu = th.mcu
        while not self.printer.is_shutdown():
            now = self.reactor.monotonic()
            left = end - mcu.estimated_print_time(now)
            if left <= 0.:
                break
            self.reactor.pause(now + left + 0.001)

    def _zmove(self, steps):
        if not steps:
            return
        self.zsteps += steps
        self._move([None, None, self.zsteps / self.spm], self.z_speed)

    def _zmove_to(self, steps):
        self._zmove(steps - self.zsteps)

    def _xy_to(self, x, y):
        self._move([x, y, None], self.speed)

    def _sync_z(self):
        self.zsteps = int(round(self.toolhead.get_position()[2] * self.spm))

    def _run(self, script):
        self.gcode.run_script_from_command(script)

    def _home(self, axes):
        self._run("G28 %s" % (axes,) if axes else "G28")
        self._sync_z()

    def _message(self, msg):
        self._run("M117 %s" % (msg,))

    def _read_raw(self):
        self.probe._adc_wait_conversion_ready(self.gcmd)
        force = self.probe._last_uncompensated_force
        return int(round(force / self.probe._force_calibration * self.norm))

    # readAveragePressure
    def _read_avg(self):
        for attempt in range(5):
            vals = []
            for i in range(PRESSURE_READS):
                try:
                    vals.append(self._read_raw())
                except self.printer.command_error:
                    self.reason = "DMS antwortet nicht"
                    return None
            if max(vals) - min(vals) < PRESSURE_TOLERANCE:
                self.last_p = int(sum(vals) / PRESSURE_READS)
                return self.last_p
            self._wait(0.1)
            if self.aborted:
                return None
        self.reason = "Druck nicht konstant"
        return None

    # readIdlePressure
    def _read_idle(self):
        out = self._read_avg()
        if out is None:
            return None
        prev = 0
        n = 0
        while abs(prev - out) > 5:
            n += 1
            if n >= 5:
                self.reason = "Leerlaufdruck schwankt"
                return None
            prev = out
            out = self._read_avg()
            if out is None:
                return None
            self._wait(0.5)
        if not IDLE_MIN <= out <= IDLE_MAX:
            self.reason = "Leerlaufdruck ausserhalb"
            return None
        return out

    def _limits(self, idle, contact, retry):
        self.c_min, self.c_max = idle - contact, idle + contact
        self.r_min, self.r_max = idle - retry, idle + retry

    def _contact(self, p):
        return p > self.c_max or p < self.c_min

    def _released(self, p):
        return self.r_min < p < self.r_max

    def _fail(self, why):
        self.reason = why
        # Fuer die Fehlersuche: Druck und Grenzen beim Fehler ins klippy.log
        logging.info("rf_heatbed_scan: %s - Z %d Schritte (letzter Punkt %s), "
                     "Druck %s, Kontakt ausserhalb %d..%d, frei %d..%d",
                     why, self.zsteps,
                     self.last_z if self.has_last else "-", self.last_p,
                     self.c_min, self.c_max, self.r_min, self.r_max)
        return R_RETRY if self.retries else R_ABORT

    def _max_comp_steps(self):
        return self._mm_steps(self.z_drive_over)

    # moveZMinusUpFast: Bett hoch bis Kontakt
    def _up_fast(self):
        st = self._mm_steps(UP_FAST_MM)
        while True:
            # Klipper faehrt nicht unter position_min:
            # schon vor dem Schritt pruefen, ob er noch erlaubt ist
            if self.zsteps - st < -self._max_comp_steps():
                return self._fail("Z ausserhalb (max. Kompensation)")
            p = self._read_avg()
            if p is None:
                return R_ABORT if self.aborted else self._fail(self.reason)
            if self._contact(p):
                return R_OK
            self._zmove(-st)
            if self._user_abort():
                return R_ABORT

    # moveZMinusUpSlow
    def _up_slow(self, acuteness):
        st = max(1, self._mm_steps(UP_SLOW_MM) // acuteness)
        while True:
            if self.zsteps - st < -self._max_comp_steps():
                return self._fail("Z ausserhalb (max. Kompensation)")
            self._wait(SLOW_STEP_DELAY)
            p = self._read_avg()
            if p is None:
                return R_ABORT if self.aborted else self._fail(self.reason)
            if self._contact(p):
                return R_OK
            self._zmove(-st)
            if self._user_abort():
                return R_ABORT

    # moveZPlusDownSlow
    def _down_slow(self, acuteness):
        start = self.zsteps
        st = max(1, self._mm_steps(DOWN_SLOW_MM) // acuteness)
        fast = self._mm_steps(DOWN_FAST_MM)
        while True:
            self._wait(SLOW_STEP_DELAY)
            p = self._read_avg()
            if p is None:
                return R_ABORT if self.aborted else self._fail(self.reason)
            if self._released(p):
                return R_OK
            self._zmove(st)
            if self._user_abort():
                return R_ABORT
            used = RETRIES - self.retries
            if self.zsteps > self._mm_steps(Z_START_MM):
                return self._fail("Z ueber Startposition")
            extra = min(used, 2) if self.retries < RETRIES else 0
            if (self.has_last
                    and abs(self.zsteps - self.last_z) > fast * (2 + extra)):
                return self._fail("Heizbett zu uneben")
            if abs(start - self.zsteps) > fast * 2 // acuteness:
                return self._fail("Z-Schritt ausserhalb")

    # moveZPlusDownFast
    def _down_fast(self):
        self.last_z = self.zsteps
        self.has_last = True
        self._zmove(self._mm_steps(self.clearance))
        return self._read_avg() is not None

    # scanHeatBed 50..54: ein Punkt, Ergebnis in zsteps
    def _measure_point(self):
        self._wait(IDLE_DELAY)
        p = self._read_avg()
        if p is None:
            return R_ABORT if self.aborted else self._fail(self.reason)
        self._limits(p, CONTACT_DELTA, RETRY_DELTA)
        for step in (lambda: self._up_fast(), lambda: self._down_slow(1),
                     lambda: self._up_slow(1), lambda: self._down_slow(8)):
            r = step()
            if r != R_OK:
                return r
        return R_OK

    # scanHeatBed 45..48: anheben, Y und Z referenzieren, zurueck, Ruhedruck
    def _retry_point(self, x, y):
        self.gcmd.respond_info("HBS: Wiederholung, noch %d - %s"
                               % (self.retries, self.reason))
        self.retries -= 1
        self._zmove(self._mm_steps(Z_START_MM))
        self._home("Y")
        self._home("Z")
        self._zmove_to(self._mm_steps(Z_START_MM))
        self.has_last = False
        self._xy_to(x, y)
        self._wait(DELAY)
        p = self._read_idle()
        if p is None:
            return False
        self._limits(p, CONTACT_DELTA, RETRY_DELTA)
        return True

    def _scan_point(self, x, y, n_retries):
        self.retries = n_retries
        while True:
            r = self._measure_point()
            if r == R_OK:
                return True
            if r == R_ABORT or self.aborted or not self.retries:
                return False
            if not self._retry_point(x, y):
                return False

    def _heaters(self):
        names = ['extruder']
        for i in range(1, 10):
            if self.printer.lookup_object('extruder%d' % i, None) is None:
                break
            names.append('extruder%d' % i)
        return names

    def _heat_wait(self, bed, hotend, secs):
        if bed:
            self._run("SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=%d"
                      % bed)
        for h in self._heaters():
            self._run("SET_HEATER_TEMPERATURE HEATER=%s TARGET=%d"
                      % (h, hotend))
        self._message("Heizen...")
        if bed:
            self._run("TEMPERATURE_WAIT SENSOR=heater_bed MINIMUM=%d"
                      % (bed - 1))
        for h in self._heaters():
            self._run("TEMPERATURE_WAIT SENSOR=%s MINIMUM=%d"
                      % (h, hotend - 1))
        # RF Repetier: Temperatur einschwingen lassen ("Heizen ... [s]")
        for s in range(secs, 0, -1):
            self._message("Heizen %3d[s]" % s)
            self._wait(1.)
            if self.aborted:
                return False
        return True

    def _heaters_off(self):
        self._run("TURN_OFF_HEATERS")

    def _end_moves(self):
        self._zmove(self._mm_steps(5))      # beim Referenzieren nicht anstossen
        self._home("")

    def _grid(self):
        def axis(a):
            pts = []
            v = self.scan_start[a]
            while v <= self.scan_end[a] + 1e-6:
                pts.append(round(v, 3))
                v += self.scan_step
            return pts
        return axis(0), axis(1)

    # ------------------------------------------------------------ Befehl
    cmd_SCAN_help = ("Heizbett-Scan mit dem Verfahren der RF-Firmware "
                     "(MODE=0 normal, 1 PLA, 2 ABS)")

    def cmd_SCAN(self, gcmd):
        mode = gcmd.get_int('MODE', 0, minval=0, maxval=2)
        save = gcmd.get_int('SAVE', 1, minval=0, maxval=1)
        self.gcmd = gcmd
        self.aborted = False
        self.reason = None
        self.has_last = False
        self.last_z = 0
        self.last_p = None
        self.c_min = self.c_max = self.r_min = self.r_max = 0
        self.back_down = None
        xs, ys = self._grid()
        if len(xs) < 2 or len(ys) < 2:
            raise gcmd.error("rf_heatbed_scan: Raster zu klein, scan_start "
                             "/ scan_end / scan_step pruefen")
        t0 = self.reactor.monotonic()
        gcmd.respond_info("HBS: Heizbett-Scan (RF Repetier), Modus %d, "
                          "%d x %d Punkte" % (mode, len(xs), len(ys)))
        self.status = {'state': 'scan', 'point': 0,
                       'points': len(xs) * len(ys)}
        try:
            ok = self._scan(gcmd, mode, xs, ys)
        except self.printer.command_error as e:
            if self.printer.is_shutdown():
                raise
            self.reason = str(e)
            ok = False
        finally:
            self.status = {'state': 'idle', 'point': 0, 'points': 0}
        if not ok:
            # Abbruch: wie RF Repetier die gespeicherte Matrix neu laden
            if not self.reason:
                self.reason = "Fehler"
            gcmd.respond_raw("!! HBS: Abbruch - %s" % (self.reason,))
            try:
                self._heaters_off()
                self._sync_z()
                self._zmove(self._mm_steps(5))
                self._home("")
            except self.printer.command_error:
                logging.exception("rf_heatbed_scan: Abbruch")
            self._run("M84")
            if 'default' in self.bed_mesh.pmgr.get_profiles():
                self._run("BED_MESH_PROFILE LOAD=default")
            self._message("Heizbett Scan Abbruch")
            return
        # 150..160: Motoren und Heizung aus, als Matrix speichern
        self._run("M84")
        self._heaters_off()
        gcmd.respond_info("HBS: fertig in %d min"
                          % ((self.reactor.monotonic() - t0) / 60.,))
        self._message("Heizbett Scan fertig")
        if save:
            self.bed_mesh.save_profile('default')
            self._run("SAVE_CONFIG")

    def _scan(self, gcmd, mode, xs, ys):
        self._run("BED_MESH_CLEAR")
        if self.printer.lookup_object('z_sense_offset', None) is not None:
            self._run("SET_Z_SENSE_OFFSET ENABLE=0")
        ok = True
        if mode in (1, 2):
            bed, hot, cal = self.pla if mode == 1 else self.abs
            ok = self._heat_wait(bed, hot, WARMUP_S)
        if ok:
            self._message("Heizbett Scan")
            self._home("")                                  # state 22
            # nach G28 steht Z auf 0 (Schalter), dann 1 mm hoch
            self._zmove_to(self._mm_steps(Z_START_MM))
            self._xy_to(xs[0], ys[0])                       # state 25
            self._wait(DELAY)                               # state 30
            p = self._read_idle()
            ok = p is not None
            if ok:
                self._limits(p, CONTACT_DELTA, RETRY_DELTA)
        # 35..55: Schlangenlinie, X aussen, Y innen
        z = [[0.] * len(xs) for _ in ys]
        n_all = len(xs) * len(ys)
        if ok:
            for ix, x in enumerate(xs):
                fwd = not (ix & 1)
                for n in range(len(ys)):
                    iy = n if fwd else len(ys) - 1 - n
                    y = ys[iy]
                    self._xy_to(x, y)
                    num = ix * len(ys) + n + 1
                    self.status['point'] = num
                    self._message("HBS %d/%d" % (num, n_all))
                    ok = self._scan_point(x, y, RETRIES)
                    if not ok:
                        break
                    z[iy][ix] = self.zsteps / self.spm
                    gcmd.respond_info("HBS: X%.1f Y%.1f Z%d Schritte = %.4f mm"
                                      % (x, y, self.zsteps, z[iy][ix]))
                    if not self._down_fast():
                        ok = False
                        break
                if not ok:
                    break
        if not ok:
            return False
        self._end_moves()                                   # state 60
        if not mode:
            self._heaters_off()
        self._set_mesh(xs, ys, z)
        # 130..148: Korrektur mit der Duese auf Drucktemperatur
        if mode in (1, 2):
            if self.cal_point is None:
                gcmd.respond_info("HBS: kein calibration_point, Korrektur "
                                  "uebersprungen")
                return True
            cx, cy = self.cal_point
            self._xy_to(cx, cy)
            self._zmove(self._mm_steps(10))
            ok = self._heat_wait(0, cal, CALIBRATION_S)
            if ok:
                self._zmove_to(self._mm_steps(Z_START_MM))
                self.has_last = False
                self._wait(DELAY)
                p = self._read_idle()
                ok = p is not None
                if ok:
                    self._limits(p, CONTACT_DELTA, RETRY_DELTA)
                    ok = self._scan_point(cx, cy, RETRIES)
            if not ok:
                return False
            # adjustCompensationMatrix
            mesh = self.bed_mesh.get_mesh()
            here = mesh.calc_z(cx, cy)
            delta = self.zsteps / self.spm - here
            z = [[v + delta for v in row] for row in z]
            self._set_mesh(xs, ys, z)
            gcmd.respond_info("HBS: Matrix fuer die Drucktemperatur um %d um "
                              "angepasst" % round(delta * 1000))
            self._end_moves()                               # state 149
        return True

    def _set_mesh(self, xs, ys, z):
        params = collections.OrderedDict()
        params['min_x'] = xs[0]
        params['max_x'] = xs[-1]
        params['min_y'] = ys[0]
        params['max_y'] = ys[-1]
        params['x_count'] = len(xs)
        params['y_count'] = len(ys)
        params['mesh_x_pps'] = 0
        params['mesh_y_pps'] = 0
        params['algo'] = 'direct'
        params['tension'] = 0.2
        mesh = bed_mesh.ZMesh(params, 'default')
        mesh.build_mesh([list(row) for row in z])
        self.bed_mesh.set_mesh(mesh)


def load_config(config):
    return RFHeatbedScan(config)
