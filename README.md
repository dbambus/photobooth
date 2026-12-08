# photobooth

A flexible Photobooth software.

This is a fork of [reuterbal/photobooth](https://github.com/reuterbal/photobooth) by Balthasar Reuter, adapted to run on an Intel NUC with a Canon EOS RP and a Canon Selphy photo printer.

It supports many different camera models, the appearance can be adapted to your likings, and it runs on many different hardware setups.

## Description
This is a Python application to build your own photobooth.

### Features
* Capture a single or multiple pictures and assemble them in an m-by-n grid layout
* Live preview during countdown
* Store assembled pictures (and optionally the individual shots)
* Printing of captured pictures (via Qt printing module or pycups)
* Highly customizable via settings menu inside the graphical user interface
* Custom background for assembled pictures
* Ability to skip single pictures in the m-by-n grid (e.g., to include a logo in the background image)
* Support for external buttons and lamps via GPIO interface
* Rudimentary WebDAV upload functionality (saves pictures to WebDAV storage) and mailer feature (mails pictures to a fixed email address)
* Theming support using [Qt stylesheets](https://doc.qt.io/qt-5/stylesheet-syntax.html)
* Boomerang-GIF mode (looping forwards and backwards) - currently incomplete: the button is there, but a normal picture is taken

### Screenshots
Screenshots produced using `CameraDummy` that produces unicolor images.

#### Theme _pastel_
<img alt="Idle screen" title="Idle screen" src="screenshots/pastel_1.png" width="280" /> <img alt="Greeter screen" title="Greeter screen" src="screenshots/pastel_2.png" width="280" /> <img alt="Countdown screen" title="Countdown screen" src="screenshots/pastel_3.png" width="280" /> <img alt="Postprocessing screen" title="Postprocessing screen" src="screenshots/pastel_4.png" width="280" /> <img alt="Settings screen" title="Settings screen" src="screenshots/pastel_settings.png" width="280" />

### Technical specifications
* Many camera models supported, thanks to interfaces to [gPhoto2](http://www.gphoto.org/), [OpenCV](https://opencv.org/),  [Raspberry Pi camera module](https://projects.raspberrypi.org/en/projects/getting-started-with-picamera)
* Tested on Standard x86 hardware and [Raspberry Pi](https://raspberrypi.org/) models 1B+, 2B, 3B, and 3B+
* Flexible, modular design: Easy to add features or customize the appearance
* Multi-threaded for responsive GUI and fast processing
* Based on [Python 3](https://www.python.org/), [Pillow](https://pillow.readthedocs.io), and [Qt](https://www.qt.io/developers/) - PyQt6, or PyQt5 as a fallback, via [qtpy](https://github.com/spyder-ide/qtpy)

### Changes in this fork
* Runs on Python 3.12+ / Debian 13 and Qt6 (PyQt5 still works)
* Canon EOS RP support: model configuration, live view kept alive, RAW+JPEG capture where only the JPEG is transferred and the RAW stays on the card; RAW capture can be switched off in the settings
* Faster capture: the camera's JPEG is passed on without re-encoding
* Canon Selphy printing via CUPS: paper size read from the printer's PPD, print offered only while the printer is available, compact print confirmation
* Progress bar while capturing, subtle animations, shutter flash
* USB trigger button firmware for an Adafruit KB2040 ([firmware/trigger-button](firmware/trigger-button))
* Optional Web GUI: the screens as an HTML/CSS page in Chromium kiosk mode, with a settings page generated from `defaults.cfg` (see [INSTALL.md](INSTALL.md#web-gui-in-kiosk-mode))

### History
Balthasar Reuter started this project for his own wedding in 2015.
See [Version 0.1](https://github.com/reuterbal/photobooth/tree/v0.1) for the original version.
Github user [hackerb9](https://github.com/hackerb9/photobooth) forked that version and added a print functionality.
The original version, based on the [pygame](https://www.pygame.org) GUI library, was later abandoned in favour of a complete rewrite with a much more modular software design, which is what this fork builds on.

## Installation and usage

### Hardware requirements
* Some computer/SoC that is able to run Python 3.9+ as well as any of the supported camera libraries
* Camera supported by gPhoto 2 (see [compatibility list](http://gphoto.org/proj/libgphoto2/support.php)), OpenCV (e.g., most standard webcams), or a Raspberry Pi Camera Module.
* Optional: External buttons and lamps (in combination with gpiozero-compatible hardware)
* Optional: On systems without GPIO pins, a USB HID keyboard device (e.g. a
  microcontroller sending Space) works just as well as a trigger button -
  see [firmware/trigger-button](firmware/trigger-button) for a ready-made
  CircuitPython example

### Installing and running the photobooth

See [installation instructions](INSTALL.md).

## Configuration and modifications
Default settings are stored in [`defaults.cfg`](photobooth/defaults.cfg) and can either be changed in the graphical user interface or by creating a file `photobooth.cfg` in the top folder and overwriting your settings there.

The software design is very modular.
Feel free to add new postprocessing components, a GUI based on some other library, etc.

## Feedback and bugs
Please report problems with this fork via its [issue tracker](https://github.com/dbambus/photobooth/issues/new?template=bug_report.md) and include your `photobooth.log` file (created automatically in the top folder) and a description of your hardware and software setup.

## License
This code is provided under AGPL v3, like the original project. See [LICENSE](LICENSE.txt).
