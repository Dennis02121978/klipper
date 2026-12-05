# DMS-Werkzeuge der RF-Firmware (RF-Repetier) fuer RF1000 / RF2000:
#
#   RF_LOAD_FILAMENT / M3913 [SPEED=1] [DIGITS=2000] [LENGTH=65]
#       Filament laden: Extruder schiebt in kleinen Schritten, bis der DMS
#       DIGITS anzeigt (Filament ist an der Duese) oder LENGTH mm durch sind.
#   RF_COLD_PULL / M3914 [DIGITS=4000] [MIN_TEMP=90] [MAX_TEMP=240] [LENGTH=100]
#       Sanfter Kaltzug: Hotend auf MIN_TEMP, langsam ziehen, das Tempo steigt
#       mit dem Weg. Steigt die Zugkraft ueber DIGITS, wird das Hotend etwas
#       waermer (bis MAX_TEMP) und es zieht weiter. Hotend am Ende aus.
#
# Werte in Digits wie in der RF-Firmware (ADS1100 auf die Skala 8 SPS / Gain 1
# umgerechnet, wie rf_heatbed_scan). Abbruch: Zurueck-Taste 1 s halten.
# Der Klipper-Puffer ist hier kein Problem: Die Schritte sind kurz und werden
# einzeln abgewartet, bevor der DMS-Wert geprueft wird.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
import toolhead as toolhead_mod

ADS1100_NORM = {8: 32768., 16: 16384., 32: 8192., 128: 2048.}
ABORT_HOLD = 1.0
MOVE_START_TIME = 0.05
LOAD_STEP = 0.1         # mm je Schritt beim Laden (RF-Firmware 0,02 mm)
PULL_STEP = 0.1         # mm je Schritt beim Kaltzug (RF-Firmware 0,005 mm)
TEMP_STEP = 3.33        # Grad mehr, wenn das Filament haengt (RF-Firmware)
PULL_RETRIES = 5


class DMSAbort(Exception):
    pass


class RFDmsTools:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.probe_name = config.get('probe', 'rf1000_load_cell_probe')
        self.probe = self.toolhead = None
        self.norm = 16384.
        self.back_down = None
        self.busy = False
        self.printer.register_event_handler('klippy:connect',
                                            self._handle_connect)
        self.printer.register_event_handler('menu_keys:back',
                                            self._handle_back)
        for name, func, desc in (
                ('RF_LOAD_FILAMENT', self.cmd_LOAD, self.cmd_LOAD_help),
                ('M3913', self.cmd_LOAD, self.cmd_LOAD_help),
                ('RF_COLD_PULL', self.cmd_PULL, self.cmd_PULL_help),
                ('M3914', self.cmd_PULL, self.cmd_PULL_help)):
            self.gcode.register_command(name, func, desc=desc)

    def _handle_connect(self):
        self.toolhead = self.printer.lookup_object('toolhead')
        self.probe = self.printer.lookup_object(self.probe_name)
        rate = int(round(1. / self.probe._report_time))
        self.norm = getattr(self.probe._mcu_adc, '_norm',
                            ADS1100_NORM.get(rate, 16384.))

    def _handle_back(self, eventtime, state):
        self.back_down = eventtime if state else None

    # ------------------------------------------------------------ Hilfen
    def _check_abort(self):
        if (self.back_down is not None
                and self.reactor.monotonic() - self.back_down >= ABORT_HOLD):
            raise DMSAbort()
        if self.printer.is_shutdown():
            raise DMSAbort()

    def _raw_digits(self):
        p = self.probe
        if p._last_uncompensated_force is None or not p._force_calibration:
            return 0.
        return p._last_uncompensated_force / p._force_calibration * self.norm

    def _next_sample(self, gcmd):
        if self.probe._last_time is None:
            raise gcmd.error("RF DMS: der DMS liefert keine Messwerte")
        self.probe._adc_wait_conversion_ready(gcmd)
        return self._raw_digits()

    def _tare(self, gcmd, n=4):
        self._next_sample(gcmd)            # erster Wert kann aelter sein
        vals = [self._next_sample(gcmd) for _ in range(n)]
        return sum(vals) / len(vals)

    def _wait(self, secs):
        end = self.reactor.monotonic() + secs
        while True:
            self._check_abort()
            now = self.reactor.monotonic()
            if now >= end:
                return
            self.reactor.pause(min(end, now + 0.05))

    def _move_e(self, dist, speed):
        # kurze Fahrt ohne den ueblichen Vorlauf, kehrt zurueck, wenn sie fertig ist
        th = self.toolhead
        pos = th.get_position()
        pos[3] += dist
        th.manual_move(pos, speed)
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

    def _heat(self, heater, temp, gcmd, wait=True):
        pheaters = self.printer.lookup_object('heaters')
        pheaters.set_temperature(heater, temp)
        if not wait:
            return
        # warten, auch beim Abkuehlen, mit Abbruch per Zurueck-Taste
        while True:
            self._check_abort()
            now = self.reactor.monotonic()
            cur, target = heater.get_temp(now)
            if abs(cur - temp) <= 2.:
                return
            self.reactor.pause(now + 0.5)

    def _start(self, gcmd):
        if self.busy:
            raise gcmd.error("RF DMS: laeuft schon")
        if self.probe is None:
            raise gcmd.error("RF DMS: %s fehlt" % (self.probe_name,))
        if self.printer.lookup_object('print_stats').get_status(
                self.reactor.monotonic())['state'] == 'printing':
            raise gcmd.error("RF DMS: nicht waehrend eines Drucks")
        self.toolhead.wait_moves()
        self.back_down = None
        self.busy = True

    # ------------------------------------------------------------ M3913
    cmd_LOAD_help = ("Filament laden, bis der DMS anspricht "
                     "(RF-Firmware M3913)")

    def cmd_LOAD(self, gcmd):
        speed = gcmd.get_float('SPEED', gcmd.get_float('F', 1., above=0.),
                               minval=1., maxval=50.)
        limit = abs(gcmd.get_float('DIGITS', gcmd.get_float('P', 2000.)))
        length = gcmd.get_float('LENGTH', 65., above=0., maxval=200.)
        self._start(gcmd)
        moved = 0.
        result = "max. Laenge erreicht"
        try:
            extruder = self.toolhead.get_extruder()
            if not extruder.get_heater().can_extrude:
                raise gcmd.error("Filament laden: Duese zu kalt")
            zero = self._tare(gcmd)
            gcmd.respond_info("Filament laden bis %.0f Digits" % (limit,))
            while moved < length:
                self._check_abort()
                d = self._raw_digits() - zero
                if abs(d) > limit:
                    result = "Filament ist da (%.0f Digits)" % (d,)
                    break
                self._move_e(LOAD_STEP, speed)
                moved += LOAD_STEP
        except DMSAbort:
            result = "abgebrochen"
        finally:
            self.busy = False
        gcmd.respond_info("Filament laden: %s, %.1f mm" % (result, moved))
        self.gcode.run_script_from_command("M117 Filament: %s" % (
            result.split(' (')[0],))

    # ------------------------------------------------------------ M3914
    cmd_PULL_help = "Sanfter Kaltzug mit dem DMS (RF-Firmware M3914)"

    def cmd_PULL(self, gcmd):
        limit = abs(gcmd.get_float('DIGITS', gcmd.get_float('P', 4000.)))
        t_min = gcmd.get_float('MIN_TEMP', 90., minval=40., maxval=200.)
        t_max = gcmd.get_float('MAX_TEMP', 240., above=t_min, maxval=280.)
        length = gcmd.get_float('LENGTH', 100., above=0., maxval=200.)
        self._start(gcmd)
        extruder = self.toolhead.get_extruder()
        heater = extruder.get_heater()
        old_min = heater.min_extrude_temp
        pulled, t = 0., t_min
        result = "fertig"
        try:
            gcmd.respond_info("Kaltzug: Hotend auf %.0f C" % (t,))
            self.gcode.run_script_from_command("M117 Kaltzug: abkuehlen")
            self._heat(heater, t, gcmd)
            # unter min_extrude_temp ziehen ist der Sinn der Sache
            heater.min_extrude_temp = 0.
            heater.can_extrude = True
            zero = self._tare(gcmd)
            retry = PULL_RETRIES
            self.gcode.run_script_from_command("M117 Kaltzug")
            while t < t_max and pulled < length:
                self._wait(2.)
                stuck = False
                while pulled < length:
                    self._check_abort()
                    if abs(self._raw_digits() - zero) > limit:
                        stuck = True
                        break
                    # Tempo steigt mit dem Weg (RF-Firmware: 0,3 bis 20 mm/s)
                    speed = 0.3
                    if pulled > 5.:
                        speed += min((pulled - 5.) * 0.2, 1.)
                    if pulled > 10.:
                        speed += (pulled - 10.) * 2.
                    self._move_e(-PULL_STEP, min(speed, 20.))
                    pulled += PULL_STEP
                if not stuck:
                    break
                if pulled < 10.:
                    t += TEMP_STEP
                    gcmd.respond_info("Kaltzug: haengt bei %.1f mm, Hotend "
                                      "%.0f C" % (pulled, t))
                    self._heat(heater, t, gcmd)
                else:
                    retry -= 1
                    if retry < 0:
                        result = "haengt bei %.1f mm" % (pulled,)
                        break
            else:
                if t >= t_max:
                    result = "Hoechsttemperatur erreicht"
        except DMSAbort:
            result = "abgebrochen"
        finally:
            heater.min_extrude_temp = old_min
            try:
                self.printer.lookup_object('heaters').set_temperature(heater, 0.)
            except Exception:
                logging.exception("rf_dms_tools: Heizung aus")
            self.busy = False
        gcmd.respond_info("Kaltzug %s: %.1f mm gezogen, Hotend max %.0f C"
                          % (result, pulled, t))
        self.gcode.run_script_from_command("M117 Kaltzug %s" % (result,))


def load_config(config):
    return RFDmsTools(config)
