# -*- coding: utf-8 -*-
# Support for menu button press tracking
#
# Copyright (C) 2018  Janar Sööt <janar.soot@gmail.com>
# Copyright (C) 2020  Kevin O'Connor <kevin@koconnor.net>
#
# This file may be distributed under the terms of the GNU GPLv3 license.

from .. import rf_beeper

LONG_PRESS_DURATION = 0.800
TIMER_DELAY = .200

class MenuKeys:
    def __init__(self, config, callback):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.callback = callback
        buttons = self.printer.load_object(config, "buttons")
        # Register rotary encoder
        encoder_pins = config.get('encoder_pins', None)
        encoder_steps_per_detent = config.getchoice('encoder_steps_per_detent',
                                                    [2, 4], 4)
        if encoder_pins is not None:
            try:
                pin1, pin2 = encoder_pins.split(',')
            except:
                raise config.error("Unable to parse encoder_pins")
            buttons.register_rotary_encoder(pin1.strip(), pin2.strip(),
                                            self.encoder_cw_callback,
                                            self.encoder_ccw_callback,
                                            encoder_steps_per_detent)
        self.encoder_fast_rate = config.getfloat('encoder_fast_rate',
                                                 .030, above=0.)
        self.last_encoder_cw_eventtime = 0
        self.last_encoder_ccw_eventtime = 0
        # Register click button
        self.is_short_click = False
        self.click_timer = self.reactor.register_timer(self.long_click_event)
        self.register_button(config, 'click_pin', self.click_callback, False)
        # RF: holding up/down repeats the key. The first key_fast_after steps
        # are single steps, after that 'fast_up' / 'fast_down' (menu inputs
        # then step 5 times as far). key_repeat_delay: 0 switches this off.
        self.repeat_delay = config.getfloat('key_repeat_delay', .500,
                                            minval=0.)
        self.repeat_time = config.getfloat('key_repeat_time', .300,
                                           above=0.)
        self.fast_after = config.getint('key_fast_after', 5, minval=0)
        self.repeat_key = None
        self.repeat_count = 0
        self.repeat_timer = self.reactor.register_timer(self.repeat_event)
        # Register other buttons
        # back with press and release: rf_heatbed_scan aborts when it is held
        self.register_button(config, 'back_pin', self.back_state_callback,
                             False)
        if self.repeat_delay:
            self.register_button(config, 'up_pin', self.up_state_callback,
                                 False)
            self.register_button(config, 'down_pin',
                                 self.down_state_callback, False)
        else:
            self.register_button(config, 'up_pin', self.up_callback)
            self.register_button(config, 'down_pin', self.down_callback)
        self.register_button(config, 'kill_pin', self.kill_callback)

    def register_button(self, config, name, callback, push_only=True):
        pin = config.get(name, None)
        if pin is None:
            return
        buttons = self.printer.lookup_object("buttons")
        if config.get('analog_range_' + name, None) is None:
            if push_only:
                buttons.register_button_push(pin, callback)
            else:
                buttons.register_buttons([pin], callback)
            return
        amin, amax = config.getfloatlist('analog_range_' + name, count=2)
        pullup = config.getfloat('analog_pullup_resistor', 4700., above=0.)
        if push_only:
            buttons.register_adc_button_push(pin, amin, amax, pullup, callback)
        else:
            buttons.register_adc_button(pin, amin, amax, pullup, callback)

    # Rotary encoder callbacks
    def encoder_cw_callback(self, eventtime):
        fast_rate = ((eventtime - self.last_encoder_cw_eventtime)
                     <= self.encoder_fast_rate)
        self.last_encoder_cw_eventtime = eventtime
        if fast_rate:
            self.callback('fast_up', eventtime)
        else:
            self.callback('up', eventtime)

    def encoder_ccw_callback(self, eventtime):
        fast_rate = ((eventtime - self.last_encoder_ccw_eventtime)
                     <= self.encoder_fast_rate)
        self.last_encoder_ccw_eventtime = eventtime
        if fast_rate:
            self.callback('fast_down', eventtime)
        else:
            self.callback('down', eventtime)

    # Click handling
    def long_click_event(self, eventtime):
        self.is_short_click = False
        self.callback('long_click', eventtime)
        return self.reactor.NEVER

    def click_callback(self, eventtime, state):
        if state:
            rf_beeper.key_tone(self.printer)
            self.is_short_click = True
            self.reactor.update_timer(self.click_timer,
                                      eventtime + LONG_PRESS_DURATION)
        elif self.is_short_click:
            self.reactor.update_timer(self.click_timer, self.reactor.NEVER)
            self.callback('click', eventtime)

    # Other button callbacks
    def back_callback(self, eventtime):
        rf_beeper.key_tone(self.printer)
        self.callback('back', eventtime)

    def back_state_callback(self, eventtime, state):
        self.printer.send_event('menu_keys:back', eventtime, state)
        if state:
            rf_beeper.key_tone(self.printer)
            self.callback('back', eventtime)

    def up_callback(self, eventtime):
        rf_beeper.key_tone(self.printer)
        self.callback('up', eventtime)

    def down_callback(self, eventtime):
        rf_beeper.key_tone(self.printer)
        self.callback('down', eventtime)

    # RF: key repeat while up/down is held
    def key_state(self, key, eventtime, state):
        if state:
            rf_beeper.key_tone(self.printer)
            self.repeat_key = key
            self.repeat_count = 1
            self.callback(key, eventtime)
            self.reactor.update_timer(self.repeat_timer,
                                      eventtime + self.repeat_delay)
        elif self.repeat_key == key:
            self.repeat_key = None
            self.reactor.update_timer(self.repeat_timer, self.reactor.NEVER)

    def repeat_event(self, eventtime):
        if self.repeat_key is None:
            return self.reactor.NEVER
        self.repeat_count += 1
        fast = self.fast_after and self.repeat_count > self.fast_after
        self.callback(('fast_' if fast else '') + self.repeat_key, eventtime)
        return eventtime + self.repeat_time

    def up_state_callback(self, eventtime, state):
        self.key_state('up', eventtime, state)

    def down_state_callback(self, eventtime, state):
        self.key_state('down', eventtime, state)

    def kill_callback(self, eventtime):
        self.printer.invoke_shutdown("Shutdown due to kill button!")
