# Command reference

`cync help` / `cync --help` lists commands. `cync help fade`, `cync fade help`, or
`cync fade --help` explains a command. Help also accepts nested paths, such as
`cync scene save help` or `cync help scene save`. Alias help follows the underlying action:
`cync help save` describes `scene save`, including its required name.
`cync help colors` shows every color name with a swatch. Help is colored only in a
terminal; pipes, `--json`, `NO_COLOR=1`, and `TERM=dumb` get plain text.

## Light selection and output

- `cync` shows fresh status for the selected light, or a setup hint if none exists.
- `cync lights` / `cync devices list` lists paired profiles.
- `cync use 1` or `cync use "Desk"` selects a profile by one-based list position
  or name. `devices select ID_OR_NAME` is the explicit selection form.
- `cync devices rename ID_OR_NAME "New name"` changes the local display name.
  `cync devices remove ID_OR_NAME` removes local metadata, without resetting the bulb.
- `--device ID_OR_NAME` targets one command without changing the selection.
  It accepts a name or ID, not a list position. Put it before the command or
  after the final subcommand.
- `--json` returns `schema_version: 1`, `ok`, and command-specific fields. Control
  success includes `verified: true` and fresh `state`; failures include `error`
  with a code and message and a nonzero exit status. A background fade instead
  returns `accepted: true`, `verified: false`, and `operation_id` after starting;
  this acknowledges acceptance, not completion. `fade status` returns the latest
  `operation` with its status and final verified state or error. JSON may contain device
  identities. `watch --json` emits a stream of JSON lines.

## Returning before the light confirms

When output is a terminal, commands that change the light are checked, queued, and
return at once, printing what was requested (`Desk → 40% · red`), not a confirmed
state. A background worker sends them in order with the usual readback verification.

- A failure is printed once, by the next command without `--json`.
- A queued command is skipped when the one right after it decides the same settings,
  so `cync 10`, `cync 20`, `cync 30` typed quickly may go straight to 30%.
- `cync status` and other commands that use the light wait for the queue first.
  `cync stop` drops waiting commands and stops a fade; it cannot undo one already sent.
- A command still waiting after two minutes is dropped and reported as failed.
- `--wait`, `--json`, pipes, and scripts keep the verified result and exit status.

## Power, brightness, and color

```sh
cync status
cync info                         # fresh status plus firmware/GATT information
cync on
cync off
cync toggle
cync 35                           # same as cync brightness 35
cync red 100                      # power on, color, then brightness
cync '#33AAFF'                    # power on and apply color
cync color blue                   # explicit color; preserves power
cync color blue 40                # explicit color plus brightness; turns on
cync rgb 255 0 0                  # explicit RGB channels, 0–255
cync 40 red                       # any order; also on red 40, red 40%
cync warm 40                      # warm white at 40%; also cool, neutral
cync +10                          # step from the current level; also -10
cync brighter                     # +20; dimmer is -20
cync rgb 255 0 0 40               # RGB channels plus brightness
cync white                        # power on, tunable-white tone 50
cync white 30 80                  # white tone 30 at 80% brightness
cync white 30                     # white tone only; preserves power
cync white 0                      # white tone 0, not brightness/off
cync set --on --brightness 40 --white 60
cync set --color red --brightness 40
```

Power, brightness, and color words combine in any order and ignore case. Giving
one twice, or combining `off` with anything else, fails before device access. A
number is brightness everywhere except directly after `white`, where the first
number is tone (`cync 40 white` sets brightness 40). Steps read fresh status first
and stop at 5% (or the current level, if lower); only `0` or `off` turns the light off. An unsigned number is absolute.

Brightness and white tone are integers 0–100. Tone runs from 0 (warmest) to 100
(coolest) and is not Kelvin. `warm`, `neutral`, and `cool` are tones 0, 50, and 100.
As shortcuts, `white` and `warm-white` use the white LEDs; `cync color white`
and `cync color warm-white` still mix RGB. Brightness 0 turns off; combining it with `--on` is
invalid. RGB and white are mutually exclusive. Explicit color-only/white-level
commands require the bulb on to obtain matching readback; a fresh off baseline
returns `LIGHT_OFF` promptly. Use `cync on` first, or combine `--on` and
`--white`/`--color` with `cync set`. The bulb
quantizes reported RGB; small differences from requested channels are expected.
Supported brightness levels can also depend on firmware: the bulb used in the
2026-10-20 review reported 6% after requests for 1% or 2%, while 5% and 10%
verified. Such a mismatch fails with `STATE_MISMATCH` after about five seconds,
naming what the bulb reports; the CLI does not declare the requested level reached. This observation is not a universal minimum. On 2026-12-29 the same bulb ignored 1–4% entirely and kept its
previous brightness; 5% was the lowest accepted level.

## Fades

```sh
cync fade 70                      # 2 seconds
cync fade 70 60                   # one minute
cync fade 70 1m                   # also one minute
cync fade on 1m                   # fade to the previous brightness
cync fade off 8                   # fade to 0%, then off
cync fade 70 --duration 1m
cync fade 70 1.5m                 # 90 seconds
cync fade 0 10m                   # fade down, then turn off at the end
cync fade 70 1m --wait            # wait for verified completion
cync fade status                 # most recent fade, including final result
cync fade cancel                 # stop at the last applied level; also cync stop
```

A fade can carry a color: `cync fade 40 red 5`, `cync red 40 5s`, or
`cync fade on warm 1m`. The color changes at the start and only brightness ramps.
In a fade the first bare number is brightness and the second is seconds; a time with
a unit can go anywhere, and turns an ordinary command into a fade (`cync off 10s`).

Use either positional TIME or `--duration`, once. Durations accept plain seconds
or case-insensitive `s`, `m`, `h` suffixes (for example, `0.1h` is six minutes).
The total must be 0.2–600 seconds; `1h` exceeds the ten-minute limit. Non-finite
and out-of-range values fail before device access.

`on` restores the last confirmed positive brightness for that light; `off` means
0%. The helper remembers a fresh level before ordinary off or fade-to-off, and
keeps that level across restarts. Intermediate fade-down values do not replace
it. If the CLI has never observed a positive level for the profile, `on` falls
back to 100%. A numeric target remains explicit. The same default two-second
duration and optional TIME/`--duration` apply to these words.

Fades ramp brightness only and power on when the target is positive. They run
on the Mac over Bluetooth, interpolating from a fresh baseline using monotonic
elapsed time. They use whole-percent steps at the original approximately 150 ms
cadence through five minutes, including repeated rounded levels. Longer fades
spread a maximum of 2000 steps out (300 ms at ten minutes). Fades never
use off as an intermediate dim level. A positive fade from off starts at the
lowest reliable brightness (5%, or a lower target); power-on may briefly restore a remembered level.

Leave the Mac in Bluetooth range. The helper asks macOS to defer App Nap and
idle sleep during the operation; closing the lid, forced sleep, radio loss, or
another controller can still interrupt it. Timer scheduling and final readback
add overhead, so command runtime is longer than the requested ramp. This is not
a hard real-time or bulb-resident schedule. Steps can be visible on long fades.

The command returns after a fresh baseline and ramp start, so the same terminal
can accept your next command. Initial connection/authentication can still take
several seconds; startup fails after the normal 35-second budget instead of
waiting for the entire requested fade duration. Starting a fade is not a claim
that its target has been reached.
`cync fade status` checks the latest operation: starting, running, completed, cancelled, or
failed. Only a matching fresh endpoint report marks completion verified. The
latest operation record is private local runtime data, not a schedule that resumes
after helper shutdown. An interrupted running operation is marked failed when
the helper restarts.

`cync status` and `info` can read the selected fading light without stopping its
ramp. Explicit `white LEVEL`, `color VALUE`, and `rgb R G B` changes also work
during a fade and verify their own setting while brightness keeps changing.
Commands that set brightness or power, including color shortcuts that power on,
replace the fade. Another fade, disconnect, shutdown, scan, or selecting another
physical light for a request stops it too. `cync fade cancel` stops further ramp writes and leaves the
last applied level. Already transmitted Bluetooth writes cannot be recalled.
The helper controls one active light/fade at a time.

Use `--wait` when scripts need the verified endpoint and a nonzero exit on failure.
A replaced foreground fade fails with `CANCELLED`. Ctrl-C stops the Python caller;
an accepted fade can continue until completion, replacement, or explicit cancel.
A connection failure leaves the light at its last applied level. Check status
after an interrupted operation.

## Scenes

```sh
cync save evening                 # same as scene save evening; reads the bulb
cync scenes                       # same as scene list
cync scene evening                # same as scene apply evening
cync scene show evening
cync scene delete evening
```

Scenes belong to the profile that saved them. Applying one to another profile
fails. Names are 1–48 letters, numbers, spaces, dots, dashes, or underscores;
quote names containing spaces. Saving an existing name replaces it. Saved RGB
comes from the bulb's quantized report. An off scene does not capture a hidden
remembered brightness or color.

## Setup and diagnostics

- `cync login` / `auth login`: interactive Cync account sign-in and device import.
  Hidden password and emailed-code prompts; mesh keys are saved to Keychain.
- `cync auth status`: local capability and saved-key counts, without key values.
- `cync auth import-legacy`: migrate credentials from the previous local app's
  Keychain entries. This does not discover a cloud account's ownership.
- `cync auth forget --device NAME`: disconnect and remove the saved mesh key.
  A key can serve several profiles on one mesh; those profiles then need setup.
- `cync scan --duration 8`: read-only discovery (1–30 seconds); does not pair.
- `cync doctor`: inspect helper, Bluetooth authorization/state, profiles, and
  secure storage. Read nested results: a successful diagnostic command can
  still report that a capability is unavailable.
- `cync watch --interval 2 --count 3`: poll fresh status, printing only changes.
  Omit count to keep watching; count measures polls, not printed changes.
- `cync test --brightness 23`: change brightness, verify, and restore the starting
  reported state, even on failure. This really changes the light.
- `cync disconnect`: release the active Bluetooth connection.
- `cync shutdown`: disconnect and stop the background helper. The next request
  launches it again. Use while idle before updating native code.

The CLI supports configured Telink Bluetooth bulbs. Wi-Fi/Matter control,
provisioning, factory reset, firmware updates, and autonomous schedules are outside
its scope. See [development and troubleshooting](development.md).
