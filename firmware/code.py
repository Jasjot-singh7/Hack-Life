import time
import board
import digitalio

# CONFIGURATION

CHORD_MODE = True            # True = 4-note chords per key, False = single root note
MIDI_CHANNEL = 1             # 1-16 for Keys 1-6
BASS_MIDI_CHANNEL = 1        # 1-16 (use 1 for synth bass, or 10 for GM drum kit)
VELOCITY = 110               # 1-127 for Keys 1-6
BASS_VELOCITY = 127          # 1-127 for Bass kick
DEBOUNCE_MS = 15             # Mechanical switch debounce in milliseconds
INVERT_TOGGLE = False        # Set True if toggle ON reads HIGH instead of LOW

# Scale-Lock settings
SCALE_ROOT = 0               # 0=C, 1=C#, 2=D, ..., 11=B
SCALES = {
    "major":            (0, 2, 4, 5, 7, 9, 11),
    "minor":            (0, 2, 3, 5, 7, 8, 10),
    "major_pentatonic": (0, 2, 4, 7, 9),
    "minor_pentatonic": (0, 3, 5, 7, 10),
    "dorian":           (0, 2, 3, 5, 7, 9, 10),
}
ACTIVE_SCALE = SCALES["major"]

KEY_CHORDS = [
    (60, 64, 67, 71),  # Key 1 (GPIO2): Cmaj7 (C4, E4, G4, B4)
    (62, 66, 69, 72),  # Key 2 (GPIO3): D7    (D4, F#4, A4, C5)
    (64, 68, 71, 74),  # Key 3 (GPIO4): E7    (E4, G#4, B4, D5)
    (65, 69, 72, 76),  # Key 4 (GPIO5): Fmaj7 (F4, A4, C5, E5)
    (67, 71, 74, 77),  # Key 5 (GPIO7): G7    (G4, B4, D5, F5)
    (69, 73, 76, 79),  # Key 6 (GPIO8): A7    (A4, C#5, E5, G5)
]
BASS_KICK_NOTE = 36          # C2


# USB MIDI SETUP (With Automatic Simulator Fallback)

HAS_USB_MIDI = False
midi = None
try:
    import usb_midi
    import adafruit_midi
    from adafruit_midi.note_on import NoteOn
    from adafruit_midi.note_off import NoteOff
    if len(usb_midi.ports) >= 2:
        midi = adafruit_midi.MIDI(midi_out=usb_midi.ports[1], out_channel=MIDI_CHANNEL - 1)
        HAS_USB_MIDI = True
except Exception:
    HAS_USB_MIDI = False

NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
def note_name(n):
    return f"{NOTE_NAMES[n % 12]}{(n // 12) - 1}"

# PIN SETUP

BUTTON_DEFS = [
    {"name": "Key 1",     "pin": board.GP2, "notes": KEY_CHORDS[0],     "channel": MIDI_CHANNEL,      "vel": VELOCITY,      "is_key": True},
    {"name": "Key 2",     "pin": board.GP3, "notes": KEY_CHORDS[1],     "channel": MIDI_CHANNEL,      "vel": VELOCITY,      "is_key": True},
    {"name": "Key 3",     "pin": board.GP4, "notes": KEY_CHORDS[2],     "channel": MIDI_CHANNEL,      "vel": VELOCITY,      "is_key": True},
    {"name": "Key 4",     "pin": board.GP5, "notes": KEY_CHORDS[3],     "channel": MIDI_CHANNEL,      "vel": VELOCITY,      "is_key": True},
    {"name": "Bass kick", "pin": board.GP6, "notes": (BASS_KICK_NOTE,), "channel": BASS_MIDI_CHANNEL, "vel": BASS_VELOCITY, "is_key": False},
    {"name": "Key 5",     "pin": board.GP7, "notes": KEY_CHORDS[4],     "channel": MIDI_CHANNEL,      "vel": VELOCITY,      "is_key": True},
    {"name": "Key 6",     "pin": board.GP8, "notes": KEY_CHORDS[5],     "channel": MIDI_CHANNEL,      "vel": VELOCITY,      "is_key": True},
]

toggle_pin = digitalio.DigitalInOut(board.GP9)
toggle_pin.direction = digitalio.Direction.INPUT
toggle_pin.pull = digitalio.Pull.UP

led_pin = digitalio.DigitalInOut(board.GP10)
led_pin.direction = digitalio.Direction.OUTPUT

DEBOUNCE_NS = DEBOUNCE_MS * 1_000_000

def read_toggle_raw():
    state = not toggle_pin.value
    return (not state) if INVERT_TOGGLE else state

def snap_to_scale(note, root_offset, intervals):
    best_note = note
    best_dist = 999
    for candidate in range(max(0, note - 12), min(127, note + 12) + 1):
        if ((candidate - root_offset) % 12) in intervals:
            dist = abs(candidate - note)
            if dist < best_dist:
                best_dist = dist
                best_note = candidate
    return best_note

def resolve_notes(btn_def, scale_lock_enabled):
    raw_notes = btn_def["notes"]
    if btn_def["is_key"] and not CHORD_MODE:
        raw_notes = (raw_notes[0],)
    resolved = []
    for n in raw_notes:
        if scale_lock_enabled:
            n = snap_to_scale(n, SCALE_ROOT, ACTIVE_SCALE)
        if 0 <= n <= 127 and n not in resolved:
            resolved.append(n)
    return resolved

note_ref_count = [[0] * 128 for _ in range(16)]

now = time.monotonic_ns()
scale_lock = read_toggle_raw()
toggle_last_raw = scale_lock
toggle_last_change = now
led_pin.value = scale_lock

print("Arcade Mash MIDI booted! USB MIDI:", "ENABLED" if HAS_USB_MIDI else "SIMULATOR LOG MODE")
print("Scale-Lock:", "ON" if scale_lock else "OFF")

buttons = []
for b in BUTTON_DEFS:
    dio = digitalio.DigitalInOut(b["pin"])
    dio.direction = digitalio.Direction.INPUT
    dio.pull = digitalio.Pull.UP
    pressed = not dio.value
    buttons.append({
        "def": b,
        "io": dio,
        "state": pressed,
        "last_raw": pressed,
        "last_change": now,
        "active_notes": [],
        "active_ch": b["channel"] - 1,
    })

def note_on(ch_idx, note, velocity):
    if note_ref_count[ch_idx][note] == 0:
        if HAS_USB_MIDI:
            midi.send(NoteOn(note, velocity, channel=ch_idx))
        else:
            print(f"  NOTE ON  ch={ch_idx + 1} | {note_name(note):>3} ({note}) vel={velocity}")
    note_ref_count[ch_idx][note] += 1

def note_off(ch_idx, note):
    if note_ref_count[ch_idx][note] > 0:
        note_ref_count[ch_idx][note] -= 1
        if note_ref_count[ch_idx][note] == 0:
            if HAS_USB_MIDI:
                midi.send(NoteOff(note, 0, channel=ch_idx))
            else:
                print(f"  NOTE OFF ch={ch_idx + 1} | {note_name(note):>3} ({note})")


# MAIN LOOP

while True:
    now = time.monotonic_ns()

    raw_toggle = read_toggle_raw()
    if raw_toggle != toggle_last_raw:
        toggle_last_raw = raw_toggle
        toggle_last_change = now
    elif raw_toggle != scale_lock and (now - toggle_last_change) >= DEBOUNCE_NS:
        scale_lock = raw_toggle
        led_pin.value = scale_lock
        if not HAS_USB_MIDI:
            print("Scale-Lock:", "ON" if scale_lock else "OFF")

    for btn in buttons:
        raw_pressed = not btn["io"].value
        if raw_pressed != btn["last_raw"]:
            btn["last_raw"] = raw_pressed
            btn["last_change"] = now
        elif raw_pressed != btn["state"] and (now - btn["last_change"]) >= DEBOUNCE_NS:
            btn["state"] = raw_pressed
            ch_idx = btn["def"]["channel"] - 1

            if raw_pressed:
                notes = resolve_notes(btn["def"], scale_lock)
                btn["active_notes"] = notes
                btn["active_ch"] = ch_idx
                if not HAS_USB_MIDI:
                    print(f"[{btn['def']['name']} PRESSED]")
                for n in notes:
                    note_on(ch_idx, n, btn["def"]["vel"])
            else:
                if not HAS_USB_MIDI:
                    print(f"[{btn['def']['name']} RELEASED]")
                for n in btn["active_notes"]:
                    note_off(btn["active_ch"], n)
                btn["active_notes"] = []

    time.sleep(0.001)
