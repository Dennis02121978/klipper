# Änderungen für RF1000 / RF2000

## 2026-12-05: Summer mit Tastenton und Melodie (`rf_beeper`)

- **Neues Modul `rf_beeper.py`:** Summer auf dem Board als Software-PWM mit Tonhöhe und Lautstärke (Tastgrad). Die Töne laufen über einen eigenen Zeitgeber und blockieren den G-Code nicht.
  - **Tastenton:** kurzer, leiser Ton bei jedem Tastendruck. `menu_keys` (Display-Tasten), `z_jog` (Z-Tasten) und `gcode_button` (E-Tasten, Pause, Weiter) rufen ihn auf, falls `[rf_beeper]` eingerichtet ist.
  - **Melodie am Druckende:** `RF_MELODY [NAME=ende|start|fehler]`, aus `PRINT_END` der Configs (Makro `_RF_MELODY`).
  - `RF_BEEP [FREQ] [MS] [VOL]`, `RF_TONES [KEY=0|1] [MELODY=0|1] [SAVE=1]` (gespeichert in `[save_variables]` als `rf_key_tone` / `rf_melody`, beim Start geladen).
  - Klipper schaltet einen Ausgang höchstens alle 100 ms um, kürzere Töne gibt es nicht.
- **Config:**
```ini
[rf_beeper]
pin: PE3          # RF1000: PA1
key_tone: True
melody: True
#key_freq: 2000
#key_volume: 0.08
#volume: 0.25
```
- **Mainsail-Einheit:** `load_cell` meldet `"unit": "F"` (Kraft), Sense Offset `"unit": "µm"`. Mainsail schreibt sonst fest „g“, mit dem Firmware Updater (rf-update) ab 3D-Artmaker 1.7.41 nimmt es diese Einheit.
- Nur Host-Code, kein Flash nötig. Nach dem Update den Klipper-Dienst neu starten.

## 2026-12-05: Filament laden per DMS und Kaltzug (`rf_dms_tools`)

- `RF_LOAD_FILAMENT` / `M3913 [SPEED] [DIGITS] [LENGTH]`: schiebt in 0,1-mm-Schritten, bis der DMS anspricht (Standard 2000 Digits) oder 65 mm durch sind.
- `RF_COLD_PULL` / `M3914 [DIGITS] [MIN_TEMP] [MAX_TEMP] [LENGTH]`: Hotend auf 90 °C, langsam ziehen, das Tempo steigt mit dem Weg. Bei zu hoher Zugkraft 3,33 °C wärmer, bis 240 °C. Hotend am Ende aus.
- Abbruch: Zurück-Taste 1 s halten. Das Modul lädt sich mit `[rf1000_load_cell_probe]` von selbst.

## 2026-12-04: DRV8711 Treiber überwachen

- **Überwachung:** Solange ein Motor eingeschaltet ist, liest `drv8711.py` jede Sekunde das STATUS-Register des Treibers. Bei Überstrom, Übertemperatur oder einem Fehler der Gate-Treiber schaltet der DRV8711 seine Endstufe ab. Die Achse bleibt dann stehen, der Druck lief bisher ohne Meldung weiter. Jetzt geht Klipper in den Shutdown mit dem Grund, zum Beispiel „drv8711 stepper_x: Treiber hat abgeschaltet: AOCP (Ueberstrom Spule A)“.
- **Unterspannung (UVLO):** Ein schlafender Treiber setzt UVLO immer wieder, nach dem Einschalten auch noch kurz danach. Das Modul löscht es, als Fehler zählt UVLO erst nach 10 s am Stück.
- **Antwort prüfen:** Das CTRL-Register muss so zurückkommen, wie es geschrieben wurde. Sonst schreibt das Modul alle Register neu (der Treiber kann sie bei einem Spannungseinbruch verloren haben). Bleibt es dreimal falsch, Shutdown mit „Treiber antwortet nicht“.
- **Befehl `DRV_STATUS STEPPER=stepper_x [CLEAR=1]`:** zeigt Strom, TORQUE (geschrieben und gelesen), Mikroschritte, CTRL und STATUS mit Klartext.
- **Mikroschritte aus `[stepper_…]`:** Der Treiber übernimmt `microsteps` aus `[stepper_x]` / `[extruder]`. Bisher galt in `[drv8711 …]` fest 32, wer nur `[stepper_x]` änderte, bekam doppelte oder halbe Wege. Steht in `[drv8711 …]` ein anderer Wert, meldet Klipper beim Start einen Config-Fehler.
- **Strom gerundet:** `current` wird auf den nächsten TORQUE-Wert gerundet statt abgeschnitten (`current: 1.79` ergibt 110 wie in der RF-Firmware, vorher 109).
- **Abschalten:** `monitor: False` in `[drv8711 …]`.
- Nur Host-Code, kein Flash nötig. Nach dem Update den Klipper-Dienst neu starten.

## 2026-12-03: Matrix Scan schneller

- **Z-Schritte ohne Vorlauf:** Klipper plant eine Bewegung aus dem Stillstand sonst 0,25 s im Voraus und prüft nur alle 100 ms, ob sie fertig ist. Bei 50 bis 80 Z-Schritten je Messpunkt dauerte ein Punkt so rund 20 Sekunden. `rf_heatbed_scan` fährt die kurzen Scan-Bewegungen jetzt mit dem kleinsten Vorlauf (0,1 s), schickt die Schritte sofort und wartet genau bis zum Ende der Bewegung. Ein Scan mit 130 Punkten braucht damit etwa ein Drittel weniger Zeit. Messverfahren, Schrittweiten und Wartezeiten bleiben gleich. Referenzfahrten (G28) laufen unverändert.
- **Fehlersuche:** Bei jeder Wiederholung schreibt das Modul den Grund, Z, den letzten Punkt, den Druck und die Grenzen ins `klippy.log`.
- Nur Host-Code, kein Flash nötig. Nach dem Update den Klipper-Dienst neu starten.

## 2026-12-03: Matrix Scan mit dem Messverfahren der RF-Firmware (`rf_heatbed_scan`)

- **Neues Modul `rf_heatbed_scan.py`, Befehl `RF_HEATBED_SCAN MODE=0|1|2 [SAVE=1]`:** Ablauf wie `scanHeatBed` in der RF-Firmware (RF-Repetier). Referenzieren, Bett 1 mm hoch, direkt zum ersten Rasterpunkt, Ruhedruck lesen, dann alle Punkte in Schlangenlinie (X außen, Y innen).
- **Messung je Punkt** in ADS1100-Digits (16 SPS, Gain 2): in 0,02-mm-Schritten hoch bis Kontakt (Ruhe ±10), in 0,004-mm-Schritten runter bis Ruhe ±5, wieder hoch bis Kontakt, in Einzelschritten runter bis Ruhe ±5. Danach 0,3 mm absenken. Fehler („Z außerhalb“, „Heizbett zu uneben“, „Druck nicht konstant“ …) wiederholen den Punkt bis zu 5 Mal mit neuem Referenzieren von Y und Z.
- **MODE 1 (PLA) / 2 (ABS):** Bett 60/100 °C und Düse(n) 100 °C, 10 min warten, scannen, danach Düse 210/240 °C für 10 min und Korrektur der ganzen Matrix am Kalibrierpunkt (wie `adjustCompensationMatrix`).
- **Ergebnis:** Bettnetz `default`, absolut zum Z-Nullpunkt, bilinear ohne Glättung (`algo: direct`). `SAVE=1` speichert mit `SAVE_CONFIG`. Beim Abbruch wird das gespeicherte Netz wieder geladen.
- **Abbrechen:** Zurück-Taste am Display 1 s halten. `menu_keys.py` meldet dafür Drücken und Loslassen der Zurück-Taste als Ereignis `menu_keys:back`.
- **Config:** `[rf_heatbed_scan]` mit `scan_start`, `scan_end`, `scan_step` (20), `calibration_point`, optional `clearance` (0.3), `speed` (80), `z_speed` (9), `z_drive_over` (Standard und höchstens `-position_min` von `stepper_z`). Der Config Creator und 3D-Artmaker tragen die Werte je Modell ein, das Display-Menü „Matrix Scan / PLA / ABS“ ruft den Befehl auf.
- Z fährt höchstens bis `position_min` unter den Schalter (`z_drive_over`).
- Nur Host-Code, kein Flash nötig. Nach dem Update den Klipper-Dienst neu starten.

## 2026-12-03: Display-Tasten halten: erst Einzelschritte, dann 5er-Schritte

- **Halten wiederholt:** Hältst du am Display die Taste hoch oder runter, wiederholt sie sich nach 0,5 s alle 0,3 s. Vorher passierte beim Halten nichts. Das gilt im Menü, beim Ändern von Werten und beim Blättern der Seiten.
- **Werte ändern:** Die ersten 5 Schritte sind einzeln, danach geht es mit dem 5-fachen Schritt weiter, und zwar auf glatte Werte (Temperatur 200, 201 … 205, 210, 215). Kurz tippen ist weiter ein einzelner Schritt. Werte mit weniger als 20 Schritten (An/Aus, Extruder 0/1) bleiben bei Einzelschritten.
- **Optionen unter `[display]`:** `key_repeat_delay` (Standard 0.5 s, 0 = aus), `key_repeat_time` (0.3 s), `key_fast_after` (5 Schritte). Je Menüpunkt `input_step_fast` (Standard 5 × `input_step`, 0 = immer `input_step`).
- Die `rf_display.cfg` aus dem Config Creator / 3D-Artmaker hat dafür bei den Temperaturen und beim Lüfter `input_step: 1` statt 5.
- Nur Host-Code, kein Flash nötig. Nach dem Update den Klipper-Dienst neu starten.

## 2026-11-30: Lauftext am Display

- **Menü:** Lange Menüpunkte liefen schon durch, jetzt mit Pause am Anfang und am Ende (`SCROLL_PAUSE` in `menu.py`). Menüpunkte mit Wert (`input`) laufen auch durch, nur nicht während der Wert geändert wird.
- **Display-Seiten:** In `[display_data]`-Vorlagen gibt es die Funktion `scroll(text, breite)`. Ist der Text länger als die Breite (Standard: Breite des Displays), läuft er durch; `~glyph~` zählt als ein Zeichen. Solange ein Text läuft, wird alle 0,4 s neu gezeichnet. Die `rf_display.cfg` aus dem Config Creator / 3D-Artmaker nutzt das für die Statuszeile (M117) und den Dateinamen, mit `if scroll is defined` auch ohne diesen Fork lauffähig.
- Nur Host-Code, kein Flash nötig. Nach dem Update den Klipper-Dienst neu starten.

## 2026-11-30: Schalter ohne Hardware (`pin: virtual`) und Klon-Druck

- **`output_pin` mit `pin: virtual`:** ein Schalter ohne Pin am Board. Mainsail zeigt ihn unter „Sonstiges“ wie einen normalen Ausgang, `SET_PIN PIN=name VALUE=0|1` schaltet ihn, Makros lesen `printer["output_pin name"].value`.
- Genutzt vom **Klon-Druck** (Datei `klon.cfg` aus dem Config Creator / 3D-Artmaker): Beide Hotends drucken dasselbe Teil, der Extruder von T1 läuft per `SYNC_EXTRUDER_MOTION` mit T0, die Temperatur folgt T0.
- Nur Host-Code, kein Flash nötig. Nach dem Update den Klipper-Dienst neu starten.

## 2026-11-30: Z-Tasten: kurz tippen und halten

- Die Z-Tasten reagieren jetzt wie in der RF-Firmware: kurz tippen fährt 0,01 mm, länger als 0,25 s halten fährt das Bett mit 9 mm/s, bis du loslässt. Vorher fuhr ein kurzer Druck 0,03 mm und erst nach 2 Sekunden Halten fuhr das Bett durchgehend mit 8 mm/s.
- Geändert ist nur die Config: `hold_delay: 0.25`, `hold_speed: 9.0` und `variable_step: 0.01` in `config/sample-rf2000-z-tasten.cfg` (und in den Configs aus dem Config Creator / 3D-Artmaker). Der Code in `z_jog.py` bleibt gleich.

## 2026-11-30: DRV8711 leiser (wie RF-Repetier)

- **Problem:** Unter Klipper zwitscherten und fiepten die Motoren im Stand mehr als mit der RF-Firmware. Nach ein bis zwei Mikroschritten war es weg, je nach Position also mal laut, mal leise.
- **Ursache:** Das Modul `drv8711.py` nutzte die Standardwerte des DRV8711 mit langer Off-Time (76 µs) und normalem Mixed Decay. Damit liegt die Chopper-Frequenz des Stromreglers im Hörbereich, vor allem an Mikroschritt-Positionen mit wenig Strom in einer Spule.
- **Geändert:** Die Standardwerte sind jetzt wie bei RF-Repetier `FEATURE_STEPPER_LESS_NOISE`: `TOFF_USECS` 16.5, `TBLANK_USECS` 2.56 mit `ABT`, `TDECAY_USECS` 2, `DECMOD` 5 (Auto Mixed Decay). Die Register 2, 3 und 4 sind damit 0x020, 0x180 und 0x504. Motorstrom und Mikroschritte bleiben unverändert.
- Wer die alten Werte will, setzt sie im Abschnitt `[drv8711 stepper_x]` usw.: `TOFF_USECS: 76`, `TBLANK_USECS: 4.3`, `TDECAY_USECS: 24`, `DECMOD: 4`.
- Nur Host-Code, kein Flash der Board-Firmware nötig. Nach dem Update den Klipper-Dienst neu starten (`FIRMWARE_RESTART` allein lädt den neuen Code nicht).

## 2026-11-29: Z-Max-Endstop: MCU-Shutdown bei schneller Fahrt nach unten behoben

- **Fehler:** Am Druckende (`G1 Z175 F1200` im PRINT_END) mit `M220 S136` lief die überwachte Fahrt mit 27,2 mm/s. Das sind bei 2560 Schritten/mm rund 70 000 Schritte/s, und der Endstop wurde im selben Takt abgefragt. Der ATmega2560 schaffte das nicht: `MCU 'mcu' shutdown: Rescheduled timer in the past`.
- **Behoben:** `rf_z_max.py` begrenzt überwachte Fahrten auf `max_speed` (Standard 10 mm/s, wie die Referenzfahrt). Das gilt auch für `z_jog` und `safe_z_home`. Fahrten unter `guard_height` sind nicht betroffen.
- Nach dem Update den Klipper-Dienst neu starten (`FIRMWARE_RESTART` lädt den neuen Code nicht).
- **Beispiel-Configs korrigiert** (ältere Beispiele mit Y0 am Y-Schalter; für den Druck die Configs aus dem Config Creator oder die ZIPs im Repo 3D-Artmaker nehmen). X max ist der Fahrweg des Schlittens; beim reinen Single (ein Hotend, eine Halterung) gilt wie in der RF-Repetier-Firmware `X_MAX_LENGTH_PRINT`, bei Dual und Dual-Schlitten der gemessene Wert:
  - `config/printer-rf2000v2-single.cfg`: X max 230 statt 210, Z max 180 statt 185 (der untere Z-Schalter löst am RF2000 v2 bei etwa Z 184 aus, Druckhöhe 175 mm), `mesh_max` 220,220 statt 225,220, `max_z_velocity` 20.
  - `config/printer-rf1000.cfg`: X max 245 statt 235, Z max 190 statt 180 (wie im Config Creator), `max_z_velocity` 20.
  - `config/printer-rf1000-mill.cfg`: X max 230 statt 235 (Repetier `X_MAX_LENGTH_MILL`), `max_z_velocity` 20. Z bleibt unverändert, weil die Fräse oben bei Z 180 referenziert und den Nullpunkt am Werkstück setzt.

## 2026-11-26: Z-Max-Endstop am RF2000 und RF2000 v2

Der untere Endschalter der Z-Achse (Pin **PH1**, wie in der RF-Repetier-Firmware) wird jetzt ausgewertet. Das Bett fährt nicht weiter als bis zum Schalter. Der RF1000 hat diesen Schalter nicht.

- **Neues Modul `rf_z_max.py`:** Ist der Schalter ausgelöst, fährt das Bett nicht weiter nach unten. Fahrten nach unten ab Z 150 (`guard_height`) laufen wie eine Referenzfahrt mit überwachtem Endstop: erst Z, dann X/Y/E auf der erreichten Höhe. Während eines Drucks bleiben Schritte bis 1 mm normale Fahrten. `FORCE_MOVE` wird nicht überwacht. `QUERY_ENDSTOPS` zeigt den Schalter als `z_max`.
- **Neuer Befehl `RF_Z_MAX_SEEK`:** fährt bis zum Schalter, auch über `position_max` hinaus, höchstens bis `seek_limit` (Standard 210 mm, wie `Z210` bei Repetier).
- **`safe_z_home.py`:** Behoben: Stand der Tisch beim Start schon ganz unten, ratterte der Motor beim Homing, weil `z_hop` blind weiter nach unten fuhr. Mit `[rf_z_max]` entfällt die Fahrt oder stoppt am Schalter.
- **`z_jog.py`:** Auch die gehaltene Z-Taste stoppt am Schalter.
- Ohne den Abschnitt `[rf_z_max]` verhält sich Klipper wie bisher. Die Firmware auf dem Board ändert sich dadurch nicht (kein Code in `src/`).

**Einschalten:** zuerst Klipper aktualisieren und den Dienst neu starten (`FIRMWARE_RESTART` lädt den neuen Code nicht), dann in die `printer.cfg`:

```ini
[rf_z_max]
pin: ^!PH1
seek_limit: 210
```

Mit dem [3D-Artmaker Installer](https://github.com/Dennis02121978/3D-Artmaker) ab 1.7.7 erledigt das `3DArtmaker-upgrade`, und „Objekt ausgeben“ im Display-Menü fährt dann bis zum Schalter. Die aktuellen Configs liegen im Repo 3D-Artmaker, nicht in den älteren Beispieldateien unter `config/`. Anleitung: [Z-Max-Endstop](https://github.com/Dennis02121978/3D-Artmaker/blob/main/INSTALLATION.md#z-max-endstop-am-rf2000-und-rf2000-v2).

> **Vor der ersten Fahrt testen:** `QUERY_ENDSTOPS` muss bei freiem Schalter `z_max:open` melden und bei gedrücktem `z_max:TRIGGERED`. Sonst `RF_Z_MAX_SEEK` und „Objekt ausgeben“ nicht benutzen.

**Geprüft:** Klipper-Testlauf ohne Hardware mit beiden Configs und Logiktest mit simuliertem Schalter. Am Drucker: „Objekt ausgeben“ stoppt am Schalter (RF2000 v2 bei Z 184,11, RF2000 bei Z 189,72), und bei Bett unten wird die Fahrt nach unten beim Homing ausgelassen. Mit 3D-Artmaker 1.7.9 gibt es dafür auch den Makro-Knopf `OBJEKT_AUSGEBEN`.

**Hinweis:** Während eines Drucks werden Schritte bis 1 mm nicht überwacht. Liegt der Schalter unter der Druckhöhe im Slicer, die Höhe dort kleiner einstellen. Seit 3D-Artmaker 1.7.10 hat der RF2000 v2 deshalb `position_max: 180` (Druckhöhe 175 mm).

## 2026-11-20 (2): Config Creator aus dem Repo entfernt

- Der Config Creator gehört nicht ins Klipper-Repo und ist hier gelöscht. Er liegt auf [3d-artmaker.de/config-creator.php](https://3d-artmaker.de/config-creator.php).

## 2026-11-20: Offizielles Klipper v0.14.0

- Klipper v0.14.0 eingemergt (10 Commits seit dem letzten Stand): Fehlerkorrekturen in `stepcompress`, `trdispatch`, `kin_extruder` und `bmi160`, `analog_in`-Berichte werten jetzt alle Messwerte aus.
- Die RF-Module (Wägezelle über `ads1100`, Sense Offset, Notfall-Pause, Display) sind nicht betroffen, es gibt keine Konfliktstellen.
- Die Version im Update Manager beginnt jetzt mit `v0.14.0`. Danach die Firmware mit dem Firmware Updater neu aufs Board schreiben.

## 2026-11-09: Objekt ausgeben bis Z 185, Startbild v1.5.7

- `config/rf_display.cfg` und `config/rf_display_rf1000.cfg`: „Objekt ausgeben“ fährt das Bett nur noch bis Z max − 5 (185 mm) wie `PRINT_END`, vorne bis `position_max`.
- Startbild zeigt v1.5.7, Stand 09.11.2026.

## 2026-11-08 (3): Display für den RF1000

- **`config/rf_display_rf1000.cfg`:** Startseiten und Menü wie in der RF-Firmware für das 16x4-Display des RF1000 (Repetier `UI_COLS 16`, Kurztexte aus `uilang.h`, Zeichensatz `a00`).
- **`config/rf_display.cfg`:** Kraftanzeige auf Seite 2 auch bei fünfstelligen Minuswerten in 20 Spalten.

## 2026-11-07 (5): Startbild 3D-Artmaker

- **`rf_display.cfg`:** Startbild `rf_splash` mit 3D-Würfel aus eigenen Zeichen, Name, Version, Fortschrittsbalken und Stand, danach Seite 1. Version und Stand im Makro `_RF_INFO`.

## 2026-11-07 (4): RF2000-Display mit 20 Spalten und westlichem Zeichensatz

- **`rf_display.cfg`:** Seiten und Menütexte für 20x4 nach den Repetier-Vorlagen für das RF2000 (`UI_COLS 20`). Gradzeichen als eigenes Zeichen, Mikrometer als „um“.
- **Display:** Neue Option `hd44780_charset` (`western` für RF2000, `a00` für RF1000). Vorher wurden die Umlaut-Codes des RF1000 verwendet, auf dem RF2000 kamen falsche Zeichen.
- **Menü:** Neue Option `menu_show_back: False` entfernt den Eintrag „..“ (das RF2000 hat eine Zurück-Taste).

## 2026-11-07 (3): Display und Menü wie in der RF-Firmware

- **`config/rf_display.cfg`:** Startseiten und Menü wie in der RF-Repetier-Firmware (deutsche Texte aus `uilang.h`), Einstellungen werden wie im EEPROM in `rf_variables.cfg` gespeichert. Siehe [DISPLAY_MENU.md](DISPLAY_MENU.md).
- **Display:** Umlaute, °, µ und ß über das Zeichen-ROM des HD44780. Neue Option `menu_pages`: hoch/runter blättern außerhalb des Menüs durch die Seiten.
- **Sense Offset:** `SET_Z_SENSE_OFFSET` setzt Schwelle und Obergrenze, ohne einzuschalten.

## 2026-11-07 (2): Sense Offset im Terminal, Display-Anzeige korrigiert

- **Sense Offset:** Meldungen im Terminal, wenn der Offset um `report_step` (Standard 0,02 mm) steigt und wenn `max_z_offset` erreicht ist. Nach dem ersten Layer folgt das Ergebnis mit höchster und mittlerer Kraft und der Zahl der Überschreitungen. `Z_SENSE_OFFSET QUERY=1` zeigt den Stand.
- **Display:** Die Statuszeile zählte beim Kürzen Leerzeichen aus der Vorlage mit (z. B. „RF2000 vS0.171“). Jetzt steht dort „RF2000 v2 S0.171“.

## 2026-11-07: Sense Offset korrigiert, Anzeige in Mainsail und Display, Menütasten

- **Sense Offset:** Homing setzt den Offset jetzt auf 0. Vorher blieb er nach dem Druck stehen und verfälschte beim nächsten Druck die Heißmessung um bis zu `max_z_offset`.
- **Sense Offset:** `max_z_height` wird an der Z-Höhe aus dem G-Code geprüft (ohne Bed Mesh und Z-Offset). Vorher zählte die Z-Höhe samt Mesh; bei einem Mesh um −0,5 mm war die Regelung bis etwa zum 4. Layer aktiv.
- **Sense Offset:** Der letzte Kraftwert für die Trend-Erkennung wird auch über der Schwelle aktualisiert. `Z_SENSE_OFFSET ENABLE=0` schaltet aus (Offset bleibt), An und Aus werden in der Konsole gemeldet.
- **Mainsail:** Unter „Sonstige“ stehen `Load Cell` (Kraft in Digits) und `Sense Offset` (in µm). Mainsail schreibt dort fest „g“ dahinter. Die Kurve „Digits“ im Temperatur-Diagramm ist im Config Creator nur noch optional.
- **Display:** Zeile 4 zeigt rechts `S0.000` (Sense Offset in mm), solange er an ist oder einen Wert hat. `menu_reverse_input: True`: Taste hoch erhöht beim Ändern von Werten, Taste runter verringert.
- **Makros:** Die Zwischenschritte der Heißmessung heißen jetzt `_HOT_Z_PROBE_STEP2` bis `_HOT_Z_PROBE_STEP5` und erscheinen nicht mehr als Knöpfe in Mainsail.

## 2026-11-06: Config Creator erweitert, Sense Offset korrigiert

- **Sense Offset:** `PRINT_START` ruft jetzt `Z_SENSE_OFFSET` auf. Vorher blieb das Modul ausgeschaltet, weil Homing es abschaltet und kein Befehl es wieder einschaltet. `max_z_height` steht jetzt in der `printer.cfg`; die Anleitung beschreibt die Regelung genau.
- **Config Creator:** getrennte Auswahl für Notfall-Pause und Flow-Kompensation, Info-Popups, DMS statt Last-Zelle, Modellbilder, bed_mesh je Modell (RF2000 v2 bicubic 6,9), Düse 0,2 bis 0,8 mm, Dual mit Düsenversatz, Filament-Schritt (PLA/PETG/manuell), Testdruck `OFFSET_TEST` und `NOZZLE_OFFSET_ADJUST` in `offset_test.cfg`, Orca-Slicer-Einstellungen mit Start- und End-G-Code.
- **Y-Achse:** Y=0 ist die Vorderkante des Betts, der Home-Schalter liegt davor (RF2000 v2: 10 mm, RF1000/RF2000: 20 mm). RF2000 v2: Bett 300 mm, vorne 15 mm frei für die Prime Line (285 mm bedruckbar), RF1000/RF2000: Y max 245 mm. Neue Felder "Y-Home vor dem Bett" und "Y frei vorne"; die Orca-Anleitung nennt den Sperrbereich.
- **Heißmessung (optional):** `HOT_Z_PROBE` misst nach dem Aufheizen an einem Zufallspunkt (Vorgabe X/Y 30 bis 50 mm) zweimal mit `PROBE` (die zweite Messung 2 mm weiter in X zählt) und setzt den Z-Offset für den Druck. Standardmäßig aus.

## 2026-11-05: Notfall-Pause, Flow-Kompensation und Digits-Kurve

Zwei Funktionen der alten RF-Firmware (Repetier) gibt es jetzt auch in Klipper, dazu eine Live-Kurve
der Last-Zelle. Alles ist standardmäßig **aus** und ändert bestehende Systeme nicht, bis der Abschnitt
in der `printer.cfg` eingetragen wird.

### Neu
- **Notfall-Pause** (`FEATURE_EMERGENCY_PAUSE`, `M3075`): Pausiert den Druck, wenn die Kraft an der Düse
  (Mittelwert über mehrere Messwerte) die eingestellten Grenzen verlässt. Aktiv nur beim Drucken und
  bei referenzierten Achsen. Danach läuft dein `PAUSE`-Makro (parken). Befehl: `RF_EMERGENCY_PAUSE`.
- **Flow-Kompensation** (`FEATURE_DIGIT_FLOW_COMPENSATION`, `M3911`): Skaliert Extrusion (`M221`) und
  Vorschub (`M220`) kraftabhängig zwischen `flow_min` und `flow_max`. Ein `M220`/`M221` des Slicers
  bleibt erhalten, die Korrektur wird daraufmultipliziert. Befehl: `RF_FLOW_COMP`.
- **Kurve "Digits"** in Mainsail: Neuer Sensortyp `rf1000_force` für `[temperature_sensor Digits]`.
  Mainsail zeigt die Einheit dort fest als "°C", gemeint ist die Kraft.
- **Config Creator:** Seite im Browser, die `printer.cfg` und `macros.cfg` erzeugt, jetzt mit
  Abschnitt für Notfall-Pause, Flow-Kompensation und Digits-Kurve sowie einer Anleitung zum Einstellen.
- Beispiel-Konfigurationen `config/printer-rf1000.cfg` und `config/printer-rf2000v2-single.cfg`
  enthalten die neuen Abschnitte als auskommentierten Block.

Dateien: `klippy/extras/rf1000_pressure_guard.py`, Anleitung in [PRESSURE_GUARD.md](PRESSURE_GUARD.md).

### Schon vorhanden (unverändert)
Sense Offset (`[z_sense_offset]`) entspricht `FEATURE_SENSIBLE_PRESSURE` (`M3909`) der Firmware.

### Aktualisieren
1. Im Mainsail unter **Maschine** "Nach Updates suchen" und Klipper aktualisieren. Der Update-Manager
   meldet neue Commits des Forks, es gibt keine neue Versionsnummer, nur der Zähler (`v0.14.0-…`) steigt.
2. **Dienst neu starten:** `sudo systemctl restart klipper`. Ein `RESTART` im Mainsail lädt bereits
   geladene Python-Module nicht neu.
3. Abschnitt `[rf1000_pressure_guard]` (und optional `[temperature_sensor Digits]`) in die `printer.cfg`
   einfügen, in dieser Reihenfolge. Grenzwerte mit `LCP_READ` neu messen.

### Wichtig
- Die Werte gelten in der Einheit von `last_force` (siehe `LCP_READ`), **nicht** in den rohen Digits der
  alten Firmware. Bitte neu messen.
- Die Korrektur über `M220`/`M221` wirkt auf neu geplante Bewegungen, also um die Klipper-Pufferzeit
  verzögert (geschätzt 1 bis 2 Sekunden), nicht in Millisekunden wie im Interrupt der Firmware.
  Die Notfall-Pause ist ein Schutz bei Verstopfung oder Verklemmen, kein Ersatz für den Not-Halt.

### Geprüft
Mock-Tests (Pause-Auslösung, Absicherungen, Flow-Skalierung, Sensortyp) laufen mit dem Klipper-Python
auf dem Raspberry Pi. Auf einem Drucker mit echtem Klipper geladen (Raspberry Pi), Sensorwerte und Befehle laufen
fehlerfrei. **Noch nicht unter echter Last im Druck getestet.**
