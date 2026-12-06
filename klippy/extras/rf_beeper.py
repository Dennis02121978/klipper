# Summer der Renkforce-Drucker (RF1000 / RF2000): Tastenton und Melodie wie in der RF-Firmware
#
# [rf_beeper]
# pin: PE3            # RF2000 / RF2000 v2 PE3, RF1000 PA1
# key_tone: True      # kurzer Klick bei jedem Tastendruck (Display, Z, E, Pause, Weiter)
# melody: True        # Melodie am Druckende (RF_MELODY, aus PRINT_END)
# key_freq: 5000      # Hz, Klick wie in der RF-Firmware (5 kHz, 2 ms, Rechteck)
# key_ms: 2           # Dauer des Klicks in ms
# key_volume: 0.5     # Tastgrad 0.01..0.5 (0.5 = Rechteck wie in der RF-Firmware), kleiner = leiser
# volume: 0.5         # Tastgrad fuer Melodie und RF_BEEP
# key_pins: ^!PH0     # weitere Tasten nur mit Ton (Standard: rechte Pfeiltaste, RF2000 ^!PH0, RF1000 ^!PH3;
#                     # leer = keine)
# melody_notes: 1047:100 1319:100 0:200 2093:300
#                     # eigene Melodie am Druckende: Hz:ms, 0 = Pause (Standard: Anfang von La Cucaracha)
#
# Befehle: RF_BEEP [FREQ=2000] [MS=100] [VOL=0.5], RF_MELODY [NAME=ende],
#          RF_TONES [KEY=0|1] [MELODY=0|1] [SAVE=1]
# Die Toene laufen ueber einen eigenen Zeitgeber und blockieren den G-Code nicht. Toene gleicher Hoehe
# werden genau im Voraus geplant (auch 2 ms). Ein Wechsel der Tonhoehe geht beim Software-PWM nur ohne
# wartende Schaltzeit, deshalb liegen zwischen zwei verschiedenen Toenen mindestens ~0,12 s.
# Gespeicherte Einstellungen (SAVE=1) liegen in [save_variables] als rf_key_tone / rf_melody.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
from . import pwm_cycle_time

MIN_TIME = 0.100            # Klipper: min_schedule_time (Vorlauf beim Senden)
LOOKAHEAD = 0.300           # Toene gleicher Hoehe so weit im Voraus senden
CHANGE_GAP = 0.020          # Tonhoehe erst wechseln, wenn der letzte Schaltpunkt so lange vorbei ist
MAX_PENDING = 6             # so viele Schaltpunkte duerfen in der MCU warten (Plaetze werden reserviert)
# Anfang von "La Cucaracha" (in C: G G G C E, G G G C E, C C H H A A G), nicht das ganze Lied.
_G6, _A6, _B6, _C7, _E7 = 1568, 1760, 1976, 2093, 2637
_CUCARACHA = [(_G6, .11), (0, .04), (_G6, .11), (0, .04), (_G6, .11), (0, .04),
              (_C7, .42), (0, .06), (_E7, .56), (0, .22),
              (_G6, .11), (0, .04), (_G6, .11), (0, .04), (_G6, .11), (0, .04),
              (_C7, .42), (0, .06), (_E7, .56), (0, .32),
              (_C7, .26), (0, .04), (_C7, .13), (0, .03), (_B6, .13), (0, .03),
              (_B6, .13), (0, .03), (_A6, .13), (0, .03), (_A6, .13), (0, .03),
              (_G6, .60)]
MELODIES = {
    # Frequenz (Hz, 0 = Pause), Dauer (s)
    'ende': _CUCARACHA,
    'start': [(1568, .10), (0, .05), (2093, .15)],
    'fehler': [(880, .25), (0, .10), (659, .40)],
}


class BeeperPin(pwm_cycle_time.MCU_pwm_cycle):
    # Wie MCU_pwm_cycle, aber Schaltpunkte ohne Wechsel der Tonhoehe gehen sofort an die MCU
    # (set_pwm_cycle schickt einen Schaltpunkt erst, wenn der vorige erreicht ist - fuer einen
    # 2-ms-Klick kaeme das Ausschalten dann zu spaet und die MCU meldet "Timer too close").
    def __init__(self, pin_params, cycle_time):
        pwm_cycle_time.MCU_pwm_cycle.__init__(self, pin_params, cycle_time,
                                              0., 0.)
        for i in range(MAX_PENDING - 1):
            self._mcu.request_move_queue_slot()
    def get_cycle_ticks(self):
        return self._cycle_ticks
    def queue_value(self, print_time, value):
        clock = self._mcu.print_time_to_clock(print_time)
        if self._invert:
            value = 1. - value
        v = int(max(0., min(1., value)) * float(self._cycle_ticks) + 0.5)
        self._set_cmd.send([self._oid, clock, v], reqclock=clock)
        self._last_clock = clock


class RFBeeper:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        ppins = self.printer.lookup_object('pins')
        pin_params = ppins.lookup_pin(config.get('pin'), can_invert=True)
        self.key_tone = config.getboolean('key_tone', True)
        self.melody_on = config.getboolean('melody', True)
        self.key_freq = config.getfloat('key_freq', 5000., minval=100.,
                                        maxval=8000.)
        self.key_dur = config.getfloat('key_ms', 2., minval=1.,
                                       maxval=200.) / 1000.
        self.key_volume = config.getfloat('key_volume', 0.5, minval=0.01,
                                          maxval=0.5)
        self.volume = config.getfloat('volume', 0.5, minval=0.01, maxval=0.5)
        notes = config.get('melody_notes', '').split()
        if notes:
            try:
                self.melody = [(float(f), float(ms) / 1000.)
                               for f, ms in (n.split(':') for n in notes)]
            except ValueError:
                raise config.error("rf_beeper: melody_notes als Hz:ms, z. B. 1047:100 0:200 2093:300")
        else:
            self.melody = MELODIES['ende']
        self.mcu_pin = BeeperPin(pin_params, 1. / self.key_freq)
        self.cycle_time = 1. / self.key_freq
        self.queue = []
        self.busy = False
        self.last_time = 0.      # print_time des letzten gesendeten Schaltpunkts
        self.pending = []        # print_times der gesendeten, noch nicht erreichten Schaltpunkte
        self.next_time = 0.      # print_time, ab der der naechste Ton beginnen darf
        self.timer = self.reactor.register_timer(self._next)
        # Tasten, die sonst nichts tun (rechte Pfeiltaste): nur Ton
        default_keys = '^!PH3' if pin_params['pin'] == 'PA1' else '^!PH0'
        key_pins = [p.strip() for p in
                    config.get('key_pins', default_keys).split(',')
                    if p.strip()]
        if key_pins:
            buttons = self.printer.load_object(config, 'buttons')
            for kp in key_pins:
                buttons.register_button_push(kp, self._key_pin_pressed)
        gcode = self.printer.lookup_object('gcode')
        gcode.register_command('RF_BEEP', self.cmd_RF_BEEP,
                               desc=self.cmd_RF_BEEP_help)
        gcode.register_command('RF_MELODY', self.cmd_RF_MELODY,
                               desc=self.cmd_RF_MELODY_help)
        gcode.register_command('RF_TONES', self.cmd_RF_TONES,
                               desc=self.cmd_RF_TONES_help)
        self.printer.register_event_handler('klippy:ready', self._ready)
        self.printer.register_event_handler('klippy:shutdown', self._stop)

    def _ready(self):
        sv = self.printer.lookup_object('save_variables', None)
        if sv is None:
            return
        v = getattr(sv, 'allVariables', {}) or {}
        if 'rf_key_tone' in v:
            self.key_tone = bool(v['rf_key_tone'])
        if 'rf_melody' in v:
            self.melody_on = bool(v['rf_melody'])

    def _stop(self):
        self.queue = []
        self.reactor.update_timer(self.timer, self.reactor.NEVER)
        self.busy = False

    def get_status(self, eventtime):
        return {'key_tone': self.key_tone, 'melody': self.melody_on,
                'playing': self.busy}

    # ------------------------------------------------------------ Abspielen
    def play(self, notes, volume):
        """notes: [(Hz, s)], Hz 0 = Pause. Ein laufendes Stueck wird ersetzt
        (schon gesendete Schaltpunkte laufen noch zu Ende)."""
        if self.printer.is_shutdown():
            return
        q = [(f, max(d, 0.001), volume) for f, d in notes]
        self.queue = q
        if not self.busy:
            self.busy = True
            self.reactor.update_timer(self.timer, self.reactor.NOW)

    def _send(self, print_time, value, cycle_time):
        mcu = self.mcu_pin.get_mcu()
        if mcu.seconds_to_clock(cycle_time) != self.mcu_pin.get_cycle_ticks():
            # neue Tonhoehe: erst wenn nichts mehr wartet (siehe _next)
            self.mcu_pin.set_pwm_cycle(print_time, value, cycle_time)
        else:
            self.mcu_pin.queue_value(print_time, value)
        self.cycle_time = cycle_time
        self.last_time = print_time
        self.pending.append(print_time)

    def _next(self, eventtime):
        mcu = self.mcu_pin.get_mcu()
        est = mcu.estimated_print_time(eventtime)
        try:
            while self.queue:
                self.pending = [t for t in self.pending if t > est]
                freq, dur, vol = self.queue[0]
                if not freq:
                    # Pause: nur die Zeit weiterschieben
                    self.next_time = max(self.next_time, est + MIN_TIME) + dur
                    self.queue.pop(0)
                    continue
                cycle = 1. / freq
                if abs(cycle - self.cycle_time) > 1e-9 \
                        and est < self.last_time + CHANGE_GAP:
                    # Tonhoehe wechseln erst, wenn nichts mehr wartet
                    return eventtime + (self.last_time + CHANGE_GAP - est)
                start = max(self.next_time + 0.001, est + MIN_TIME)
                if start - est > LOOKAHEAD:
                    return eventtime + (start - est - LOOKAHEAD + 0.05)
                if len(self.pending) > MAX_PENDING - 2:
                    # MCU-Warteschlange voll: warten, bis der naechste Schaltpunkt vorbei ist
                    return eventtime + max(0.005, min(self.pending) - est + 0.005)
                self.queue.pop(0)
                self._send(start, vol, cycle)
                self._send(start + dur, 0., cycle)
                self.next_time = start + dur
        except Exception:
            logging.exception("rf_beeper: Ton konnte nicht gesendet werden")
            self.queue = []
            self.busy = False
            return self.reactor.NEVER
        # fertig, sobald der letzte Schaltpunkt vorbei ist
        if est < self.next_time:
            return eventtime + (self.next_time - est) + 0.01
        self.busy = False
        return self.reactor.NEVER

    def click(self):
        """Tastenton (von menu_keys, z_jog und gcode_button aufgerufen)."""
        if self.key_tone and not self.busy:
            self.play([(self.key_freq, self.key_dur)], self.key_volume)

    def _key_pin_pressed(self, eventtime):
        self.click()

    # ------------------------------------------------------------ Befehle
    cmd_RF_BEEP_help = "Ton auf dem Summer (FREQ Hz, MS Dauer, VOL Lautstaerke)"

    def cmd_RF_BEEP(self, gcmd):
        freq = gcmd.get_float('FREQ', 2000., minval=100., maxval=8000.)
        ms = gcmd.get_float('MS', 100., minval=1., maxval=5000.)
        vol = gcmd.get_float('VOL', self.volume, minval=0.01, maxval=0.5)
        self.play([(freq, ms / 1000.)], vol)

    cmd_RF_MELODY_help = "Melodie auf dem Summer (NAME=ende|start|fehler)"

    def cmd_RF_MELODY(self, gcmd):
        name = gcmd.get('NAME', 'ende').lower()
        if name not in MELODIES:
            raise gcmd.error("RF_MELODY: NAME=%s" % ("|".join(sorted(MELODIES))))
        if name == 'ende' and not self.melody_on and not gcmd.get_int('FORCE', 0):
            return
        self.play(self.melody if name == 'ende' else MELODIES[name], self.volume)

    cmd_RF_TONES_help = "Tastenton (KEY=0|1) und Melodie am Druckende (MELODY=0|1)"

    def cmd_RF_TONES(self, gcmd):
        key = gcmd.get_int('KEY', None, minval=0, maxval=1)
        mel = gcmd.get_int('MELODY', None, minval=0, maxval=1)
        if key is not None:
            self.key_tone = bool(key)
        if mel is not None:
            self.melody_on = bool(mel)
        if gcmd.get_int('SAVE', 0) and \
                self.printer.lookup_object('save_variables', None) is not None:
            gcode = self.printer.lookup_object('gcode')
            if key is not None:
                gcode.run_script_from_command(
                    "SAVE_VARIABLE VARIABLE=rf_key_tone VALUE=%d" % key)
            if mel is not None:
                gcode.run_script_from_command(
                    "SAVE_VARIABLE VARIABLE=rf_melody VALUE=%d" % mel)
        gcmd.respond_info("Tastenton %s, Melodie am Druckende %s" % (
            "an" if self.key_tone else "aus", "an" if self.melody_on else "aus"))


def key_tone(printer):
    """Tastenton, falls [rf_beeper] eingerichtet ist (fuer andere Module)."""
    b = printer.lookup_object('rf_beeper', None)
    if b is not None:
        try:
            b.click()
        except Exception:
            logging.exception("rf_beeper: Tastenton")


def load_config(config):
    return RFBeeper(config)
