# Support for DRV8711 stepper driver
#
# Copyright (C) 2020-2022 Martin Hierholzer <martin@hierholzer.info>
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import logging
from . import bus

ISGAIN_OPTIONS = {5: 0, 10: 1, 20: 2, 40: 3}
MODE_OPTIONS = {1: 0, 2: 1, 4: 2, 8: 3, 16: 4, 32: 5, 64: 6, 128: 7, 256: 8}
DTIME_OPTIONS = {400: 0, 450: 1, 650: 2, 850: 3}
OCPTH_OPTIONS = {250: 0, 500: 1, 750: 2, 1000: 3}
OCPDEG_OPTIONS = {1: 0, 2: 1, 4: 2, 8: 3}
TDRIVEN_OPTIONS = {250: 0, 500: 1, 1000: 2, 2000: 3}
TDRIVEP_OPTIONS = {250: 0, 500: 1, 1000: 2, 2000: 3}
IDRIVEN_OPTIONS = {100: 0, 200: 1, 300: 2, 400: 3}
IDRIVEP_OPTIONS = {50: 0, 100: 1, 150: 2, 200: 3}

# STATUS register (7), bits 0..7
STATUS_BITS = [
    ('OTS', "Uebertemperatur"),
    ('AOCP', "Ueberstrom Spule A"),
    ('BOCP', "Ueberstrom Spule B"),
    ('APDF', "Gate-Treiber Spule A"),
    ('BPDF', "Gate-Treiber Spule B"),
    ('UVLO', "Unterspannung"),
    ('STD', "Stall"),
    ('STDLAT', "Stall (gespeichert)"),
]
# OTS, AOCP, BOCP, APDF, BPDF, UVLO: the driver has switched its bridges off
FAULT_MASK = 0x3F
UVLO_BIT = 0x20
# A sleeping DRV8711 (enable pin off) sets UVLO again and again, after the
# motor comes on it may still show up for a few seconds (RF2000: up to 2 s
# after a Klipper start). It is cleared each time. Only if it stays for 10 s
# it counts as a fault. A real supply loss also switches off the board MCU.
MAX_UVLO_CLEARS = 10
CHECK_INTERVAL = 1.
# CTRL register read back wrong this many times in a row -> shutdown
MAX_READ_FAILS = 3


def status_text(status, mask=0xFF):
    names = ["%s (%s)" % (name, text)
             for bit, (name, text) in enumerate(STATUS_BITS)
             if status & mask & (1 << bit)]
    return ", ".join(names) if names else "ok"


class DRV8711:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.name = config.get_name()
        self.stepper_name = ' '.join(self.name.split()[1:])
        self.spi = bus.MCU_SPI_from_config(config, 0, default_speed=1000000,
                                           cs_active_high=True)
        self.printer.register_event_handler(
            "klippy:connect", self.handle_connect)

        self.regs = {}

        # Microsteps come from the [stepper_x] / [extruder] section, so the
        # driver always matches the steps Klipper sends
        stepper_config = config.getsection(self.stepper_name)
        microsteps = stepper_config.getint('microsteps', None)
        if microsteps not in MODE_OPTIONS:
            raise config.error(
                "[%s]: microsteps %s, der DRV8711 kann 1, 2, 4 ... 256"
                % (self.stepper_name, microsteps))
        own = config.getint('microsteps', None)
        if own is not None and own != microsteps:
            raise config.error(
                "[%s]: microsteps %d passt nicht zu [%s] microsteps %d. "
                "Die Zeile in [%s] entfernen, der Wert kommt aus [%s]."
                % (self.name, own, self.stepper_name, microsteps,
                   self.name, self.stepper_name))
        self.microsteps = microsteps
        self.regs['MODE'] = MODE_OPTIONS[microsteps]

        self.regs['ISGAIN'] = config.getchoice(
            'gain', ISGAIN_OPTIONS, default=20)
        gain = [k for k, v in ISGAIN_OPTIONS.items() if v ==
                self.regs['ISGAIN']][0]

        shunt = config.getfloat('shunt', 0.033)
        self.current = config.getfloat('current', 1.75, above=0.)
        self.regs['TORQUE'] = int(
            round(self.current / 2.75 * 256 * gain * shunt))

        # low-level register configuration, see datasheet for details
        # Defaults wie RF-Repetier FEATURE_STEPPER_LESS_NOISE
        # (RF_DRV8711_LESS_NOISE): TOFF 16.5 us, TBLANK 2.56 us mit ABT,
        # TDECAY 2 us, DECMOD 5 (auto mixed decay). Mit den alten Werten
        # (TOFF 76 us, mixed decay) lag die Chopper-Frequenz im Hoerbereich,
        # der Motor pfiff im Stand je nach Mikroschritt-Position.
        self.regs['DTIME'] = config.getchoice(
            'DTIME', DTIME_OPTIONS, default=850)
        self.regs['TOFF'] = \
            int(config.getfloat('TOFF_USECS', default=16.5,
                minval=0.5, maxval=128.)*2) - 1
        self.regs['TBLANK'] = \
            int(config.getfloat('TBLANK_USECS',
                default=2.56, minval=1., maxval=5.12)/0.020)
        self.regs['ABT'] = config.getboolean('ABT', True)
        self.regs['TDECAY'] = \
            int(config.getfloat('TDECAY_USECS', minval=0., maxval=127.5, \
            default=2)*2)
        self.regs['DECMOD'] = config.getint(
            'DECMOD', minval=0, maxval=5, default=5)

        self.regs['OCPTH'] = config.getchoice(
            'OCPTH', OCPTH_OPTIONS, default=250)
        self.regs['OCPDEG'] = config.getchoice(
            'OCPDEG', OCPDEG_OPTIONS, default=1)
        self.regs['TDRIVEN'] = config.getchoice(
            'TDRIVEN', TDRIVEN_OPTIONS, default=2000)
        self.regs['TDRIVEP'] = config.getchoice(
            'TDRIVEP', TDRIVEP_OPTIONS, default=2000)
        self.regs['IDRIVEN'] = config.getchoice(
            'IDRIVEN', IDRIVEN_OPTIONS, default=100)
        self.regs['IDRIVEP'] = config.getchoice(
            'IDRIVEP', IDRIVEP_OPTIONS, default=50)

        self.reg_values = self._build_registers()

        # Fault watch: while the motor is on, read CTRL and STATUS once per
        # second. On overcurrent, overtemperature, gate driver fault or
        # undervoltage the DRV8711 switches its bridges off, the axis stops
        # and the print would go on without it.
        self.monitor = config.getboolean('monitor', True)
        self.check_timer = None
        self.uvlo_count = 0
        self.read_fails = 0
        # periodic check and DRV_STATUS share the SPI response handler
        self.mutex = self.printer.get_reactor().mutex()
        self.stepper_enable = self.printer.load_object(config,
                                                       "stepper_enable")
        gcode = self.printer.lookup_object("gcode")
        gcode.register_mux_command("DRV_STATUS", "STEPPER",
                                   self.stepper_name,
                                   self.cmd_DRV_STATUS,
                                   desc=self.cmd_DRV_STATUS_help)

    def _build_registers(self):
        # Note: Some registers are kept at fixed values, since changing them
        # does not make sense for our use cases. Also stall detection is not
        # supported (yet).
        ENBL = 1
        reg0 = ENBL | (self.regs['MODE'] << 3) | (self.regs['ISGAIN'] << 8) | \
            (self.regs['DTIME'] << 10)
        reg1 = max(min(self.regs['TORQUE'], 255), 0)
        reg2 = self.regs['TOFF']
        reg3 = self.regs['TBLANK'] | self.regs['ABT'] << 8
        reg4 = self.regs['TDECAY'] | self.regs['DECMOD'] << 8
        reg5 = 0
        reg6 = self.regs['OCPTH'] | self.regs['OCPDEG'] << 2 |      \
            self.regs['TDRIVEN'] << 4 | self.regs['TDRIVEP'] << 6 |   \
            self.regs['IDRIVEN'] << 8 | self.regs['IDRIVEP'] << 10
        reg7 = 0
        return [reg0, reg1, reg2, reg3, reg4, reg5, reg6, reg7]

    def write_all(self):
        for reg, val in enumerate(self.reg_values):
            self.writeRegister(reg, val)

    def handle_connect(self):
        self.write_all()
        if self.monitor:
            enable_line = self.stepper_enable.lookup_enable(self.stepper_name)
            enable_line.register_state_callback(self._handle_stepper_enable)

    def writeRegister(self, register, data):
        hi = (register << 4) | ((data & 0x0F00) >> 8)
        lo = data & 0x00FF
        self.spi.spi_send([hi, lo])

    def readRegister(self, register):
        # Bit 15 = read, address in bits 14..12, data comes back in bits 11..0
        with self.mutex:
            params = self.spi.spi_transfer([0x80 | (register << 4), 0x00])
        resp = bytearray(params['response'])
        return ((resp[0] << 8) | resp[1]) & 0x0FFF

    # Fault watch, active while the motor is enabled
    def _handle_stepper_enable(self, print_time, is_enable):
        reactor = self.printer.get_reactor()
        def cb(eventtime):
            if is_enable:
                self._start_checks(print_time)
            else:
                self._stop_checks()
        reactor.register_callback(cb)

    def _start_checks(self, print_time):
        self._stop_checks()
        reactor = self.printer.get_reactor()
        curtime = reactor.monotonic()
        # The enable pin switches at print_time, which may lie ahead. First
        # check one second after the driver has woken up.
        est = self.spi.get_mcu().estimated_print_time(curtime)
        delay = max(0., print_time - est) + CHECK_INTERVAL
        self.read_fails = 0
        self.uvlo_count = 0
        self.check_timer = reactor.register_timer(self._do_check,
                                                  curtime + delay)

    def _stop_checks(self):
        if self.check_timer is None:
            return
        self.printer.get_reactor().unregister_timer(self.check_timer)
        self.check_timer = None

    def _do_check(self, eventtime):
        reactor = self.printer.get_reactor()
        try:
            status = self.readRegister(7) & 0xFF
            ctrl = self.readRegister(0)
        except self.printer.command_error as e:
            self.printer.invoke_shutdown(str(e))
            return reactor.NEVER
        if ctrl != self.reg_values[0]:
            # Driver reset (supply dropped) or no answer on SDATO. STATUS is
            # not trusted then.
            self.read_fails += 1
            logging.warning("drv8711 %s: CTRL liest 0x%03x statt 0x%03x"
                            " (%d/%d), Register neu geschrieben",
                            self.stepper_name, ctrl, self.reg_values[0],
                            self.read_fails, MAX_READ_FAILS)
            if self.read_fails >= MAX_READ_FAILS:
                msg = ("drv8711 %s: Treiber antwortet nicht oder verliert"
                       " seine Einstellungen (CTRL 0x%03x statt 0x%03x)" % (
                           self.stepper_name, ctrl, self.reg_values[0]))
                self.printer.invoke_shutdown(msg)
                return reactor.NEVER
            self.write_all()
            return eventtime + CHECK_INTERVAL
        self.read_fails = 0
        faults = status & FAULT_MASK
        if faults == UVLO_BIT and self.uvlo_count < MAX_UVLO_CLEARS:
            self.uvlo_count += 1
            if self.uvlo_count <= 3:
                logging.info("drv8711 %s: UVLO geloescht (%d/%d)",
                             self.stepper_name, self.uvlo_count,
                             MAX_UVLO_CLEARS)
            self.writeRegister(7, 0)
            return eventtime + CHECK_INTERVAL
        if faults:
            msg = "drv8711 %s: Treiber hat abgeschaltet: %s (STATUS 0x%02x)" % (
                self.stepper_name, status_text(status, FAULT_MASK), status)
            logging.error(msg)
            self.printer.invoke_shutdown(msg)
            return reactor.NEVER
        self.uvlo_count = 0
        return eventtime + CHECK_INTERVAL

    cmd_DRV_STATUS_help = "Status eines DRV8711 Treibers anzeigen"
    def cmd_DRV_STATUS(self, gcmd):
        status = self.readRegister(7) & 0xFF
        ctrl = self.readRegister(0)
        torque = self.readRegister(1) & 0xFF
        enabled = self.stepper_enable.lookup_enable(
            self.stepper_name).is_motor_enabled()
        gcmd.respond_info(
            "drv8711 %s: Strom %.2f A (TORQUE %d, gelesen %d), 1/%d Mikroschritte,"
            " Motor %s\nCTRL 0x%03x (soll 0x%03x)\nSTATUS 0x%02x: %s"
            % (self.stepper_name, self.current, self.reg_values[1], torque,
               self.microsteps, "an" if enabled else "aus", ctrl,
               self.reg_values[0], status, status_text(status)))
        if gcmd.get_int('CLEAR', 0):
            self.writeRegister(7, 0)
            gcmd.respond_info("STATUS geloescht")


def load_config_prefix(config):
    return DRV8711(config)
