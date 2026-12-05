# Summer der Renkforce-Drucker (RF1000 / RF2000): leiser Tastenton und Melodie
#
# [rf_beeper]
# pin: PE3            # RF2000 / RF2000 v2 PE3, RF1000 PA1
# key_tone: True      # kurzer, leiser Ton bei jedem Tastendruck (Display, Z, E, Pause)
# melody: True        # Melodie am Druckende (RF_MELODY, aus PRINT_END)
# key_freq: 2000      # Hz
# key_volume: 0.08    # Tastgrad 0.01..0.5, kleiner = leiser
# volume: 0.25        # Tastgrad fuer Melodie und RF_BEEP
# melody_notes: 1047:100 1319:100 0:200 2093:300
#                     # eigene Melodie am Druckende: Hz:ms, 0 = Pause (Standard: Shave and a Haircut, zweimal)
#
# Befehle: RF_BEEP [FREQ=2000] [MS=100] [VOL=0.25], RF_MELODY [NAME=ende],
#          RF_TONES [KEY=0|1] [MELODY=0|1] [SAVE=1]
# Die Toene laufen ueber einen eigenen Zeitgeber und blockieren den G-Code nicht.
# Klipper schaltet einen Ausgang hoechstens alle 100 ms um, kuerzere Toene gibt es nicht.
# Gespeicherte Einstellungen (SAVE=1) liegen in [save_variables] als rf_key_tone / rf_melody.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
from . import pwm_cycle_time

MIN_TIME = 0.100            # Klipper: min_schedule_time
# "Shave and a Haircut - two bits" (C G G A G - H C), eine Oktave hoch, zweimal hintereinander.
# Viertel 0,4 s, Achtel 0,15 s, nach jedem Ton 0,1 s Luecke (play()).
_SHAVE = [(2093, .4), (1568, .15), (1568, .15), (1760, .4), (1568, .4), (0, .5),
          (1976, .4), (2093, .4)]
MELODIES = {
    # Frequenz (Hz, 0 = Pause), Dauer (s)
    'ende': _SHAVE + [(0, .8)] + _SHAVE,
    'start': [(1568, .10), (2093, .15)],
    'fehler': [(880, .25), (0, .10), (659, .40)],
}


class RFBeeper:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        ppins = self.printer.lookup_object('pins')
        pin_params = ppins.lookup_pin(config.get('pin'), can_invert=True)
        self.key_tone = config.getboolean('key_tone', True)
        self.melody_on = config.getboolean('melody', True)
        self.key_freq = config.getfloat('key_freq', 2000., minval=100.,
                                        maxval=8000.)
        self.key_volume = config.getfloat('key_volume', 0.08, minval=0.01,
                                          maxval=0.5)
        self.volume = config.getfloat('volume', 0.25, minval=0.01, maxval=0.5)
        notes = config.get('melody_notes', '').split()
        if notes:
            try:
                self.melody = [(float(f), float(ms) / 1000.)
                               for f, ms in (n.split(':') for n in notes)]
            except ValueError:
                raise config.error("rf_beeper: melody_notes als Hz:ms, z. B. 1047:100 0:200 2093:300")
        else:
            self.melody = MELODIES['ende']
        self.mcu_pin = pwm_cycle_time.MCU_pwm_cycle(
            pin_params, 1. / self.key_freq, 0., 0.)
        self.cycle_time = 1. / self.key_freq
        self.queue = []
        self.busy = False
        self.timer = self.reactor.register_timer(self._next)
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
        """notes: [(Hz, s)], Hz 0 = Pause. Ein laufender Ton wird ersetzt."""
        if self.printer.is_shutdown():
            return
        q = []
        for freq, dur in notes:
            q.append((freq, max(dur, MIN_TIME), volume))
            if freq:
                q.append((0, MIN_TIME, 0.))   # kurze Luecke zwischen den Toenen
        if q and q[-1][0] != 0:
            q.append((0, MIN_TIME, 0.))
        self.queue = q
        if not self.busy:
            self.busy = True
            self.reactor.update_timer(self.timer, self.reactor.NOW)

    def _next(self, eventtime):
        if not self.queue:
            self.busy = False
            return self.reactor.NEVER
        freq, dur, vol = self.queue.pop(0)
        mcu = self.mcu_pin.get_mcu()
        print_time = mcu.estimated_print_time(eventtime) + MIN_TIME
        if freq:
            self.cycle_time = 1. / freq
        try:
            self.mcu_pin.set_pwm_cycle(print_time, vol if freq else 0.,
                                       self.cycle_time)
        except Exception:
            logging.exception("rf_beeper: Ton konnte nicht gesendet werden")
            self.queue = []
            self.busy = False
            return self.reactor.NEVER
        return eventtime + dur

    def click(self):
        """Tastenton (von menu_keys, z_jog und gcode_button aufgerufen)."""
        if self.key_tone and not self.busy:
            self.play([(self.key_freq, MIN_TIME)], self.key_volume)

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
