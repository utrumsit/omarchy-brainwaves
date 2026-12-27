# Brainwaves — beats, noise colors, and rain for the Omarchy bar

![Brainwaves popup](preview.png)

`omarchy-brainwaves` (plugin id `utrumsit.brainwaves`) is a fork of
[Callum Lees's omarchy-binaural](https://github.com/CallumLees/omarchy-binaural).
It is a minimal beat suite for the Omarchy bar: binaural or isochronic tones,
eight presets, six noise colors (including two tinnitus-oriented beds), and rain,
each with its own level control.

Binaural mode needs headphones: a binaural beat is the difference between two
slightly different tones, one in each ear. Isochronic mode pulses one tone in
both ears, so it works on speakers too. The carrier defaults to **200 Hz**
(drag the hero sine for **60–500 Hz**; double-click or right-click resets to 200).

## Presets

| Preset | Effect | Rate | What plays |
|---|---|---|---|
| Delta | Deep rest | 2 Hz | Beat tones (binaural or isochronic) |
| Theta | Wind down | 6 Hz | Beat tones |
| Alpha | Creative work | 10 Hz | Beat tones |
| SMR | Calm focus | 14 Hz | Beat tones |
| Beta | Problem solving | 20 Hz | Beat tones |
| Gamma | Peak Focus | 40 Hz | 40 Hz amplitude-modulated tone, same in both ears |
| Focus | Steady attention | 16 Hz | Pink noise amplitude-modulated at 16 Hz |
| Breathe | Slow breathing | 0.1 Hz | Brown-noise "ocean swell", 6 breaths per minute (4 s rise, 6 s fall) |

A binaural beat stops fusing into one beating sound above about 30 Hz, so in
binaural mode Gamma is rendered as a 40 Hz sinusoidal amplitude modulation of a
single carrier heard in both ears. In isochronic mode it is the usual 40 Hz pulse.
Focus and Breathe replace the tones with their own noise voice; the noise and
rain beds underneath stay steady.

## Binaural and isochronic modes

Click the Hz pill in the popup to switch between **binaural** and
**isochronic**. In isochronic mode the pill reads e.g. `10 Hz · iso`, and the
idle hint reads "Speakers OK" instead of "Headphones". Switching is click-free:
the tone dips to silence for a moment while the mode changes. The mode is
remembered between sessions.

## Noise colors

The noise bed can be one of six colors. Every color is loudness-matched to the
brown bed (within about 1 dB), and switching colors crossfades over about 50 ms,
so there is no jump in volume and no click.

| Color | Sound |
|---|---|
| `brown` | Brown noise (default), about −6 dB per octave |
| `pink` | Pink noise, about −3 dB per octave |
| `white` | White noise, flat spectrum |
| `gray` | White noise shaped toward equal perceived loudness: gentle low cut, a dip around 3 kHz where hearing is most sensitive, a lift toward 8–12 kHz |
| `mask` | Narrowband noise centered on a chosen frequency, for partial masking of tinnitus |
| `notch` | Pink noise with a notch about one octave wide around a chosen frequency |

For `mask` and `notch`, the center frequency (`MASKFREQ`) runs from
**2000 to 12000 Hz**, default **6000 Hz**, in 500 Hz steps. The mask band drifts
slowly (±3% at about 0.08 Hz) so it sounds natural rather than static.

On the noise icon in the popup:

| Gesture | Result |
|---|---|
| Left click | Noise on / off |
| Vertical drag | Noise volume |
| Scroll wheel | Next / previous color (up = next, down = previous) |
| Right click | Next color (does not toggle the noise) |
| Shift + scroll wheel | When the color is `mask` or `notch`: move the center frequency by 500 Hz |

The caption under the noise icon shows the current color, plus the volume
percent on hover; while you Shift-scroll a mask or notch bed it briefly shows
the frequency (e.g. `6k`).

## Steady beds

The rain and noise beds are **not** modulated by the beat. They stay at a steady
level under the tones, so the bed does not pulse along with the beat.

## Fade-out timer

An optional sleep timer, off by default, is set over IPC:
`omarchy-shell brainwaves timer 30` fades everything out after 30 minutes.
The whole mix fades smoothly to silence over the final 30 seconds (or over the
whole duration if the timer is shorter), then the generator stops and is not
restarted. `timer off` cancels it; if a fade had already begun, the level
comes back smoothly. A new timer replaces the old one; values above 24 hours
are clamped to 24 hours. The timer is not saved between sessions.

## The popup

Noise and rain icons sit on the top-right; the beat control is the oscilloscope
in the middle: click to mute/unmute, drag to change volume. Drag the hero sine
(top-left) to change **carrier Hz** (60–500). Pointer clicks sync the keyboard
highlight to that control.

A small **?** button tucked in just left of the noise icon — or the **?** key —
swaps the preset grid for a one-screen gesture cheat sheet in place; the popup
keeps its size. **Esc** closes the cheat sheet first, then the popup. The cheat
sheet ends with a compact **Reset defaults** button: it puts every tunable
parameter — carrier, tone mode, noise color, mask/notch frequency, and all four
volume levels — back on its default, cancels any fade-out timer, and retunes a
running mix in place. The selected preset and whatever is currently playing are
kept, and a stopped Brainwaves stays stopped; the button confirms with
"Defaults restored" for a moment. The same reset is available over IPC as
`omarchy-shell brainwaves reset`.

Noise is generated in-process; rain is Moodist's **Light Rain** sample decoded
once to PCM and mixed in the same stream (see `THIRD_PARTY.md`).

Right-click the bar icon to mute tones, noise, and rain; right-click again
restores the same mix.

## Bar widget

| Action | Result |
|---|---|
| Left click | Open / close the popup |
| Right click | Mute all / restore previous mix |

While playing, the bar shows the beat name.

## Requirements

- Omarchy with the Quattro shell (`omarchy-shell`, Quickshell based).
- `python3` (standard library only) and `pw-play` (PipeWire) or `paplay`.
- `ffmpeg` to decode the rain sample on first use (PCM cached under
  `$XDG_CACHE_HOME/utrumsit.brainwaves/rain/`, never beside assets).

No sudo. No `mpv`.

## Install

```bash
omarchy plugin add https://github.com/utrumsit/omarchy-brainwaves --enable
```

Or from a clone:

```bash
cp -a . ~/.config/omarchy/plugins/utrumsit.brainwaves
omarchy-restart-shell
omarchy plugin enable utrumsit.brainwaves --section center
```

## Remove

```bash
omarchy plugin remove utrumsit.brainwaves
```

## Keyboard (in the popup)

With the popup open:

| Key | Action |
|---|---|
| Arrow keys (or `h` `j` `k` `l`) | Move focus across carrier, amplitude, noise, rain, and the eight presets |
| Tab / Shift+Tab | Move focus forward / backward |
| Shift+Up / Shift+Down (or Shift+K / Shift+J) | Nudge focused header control (carrier ±1 Hz, volumes ±1%; hold to ramp) |
| Enter / Space | On/off for focused header control (tones / amplitude / noise / rain); play/toggle preset |
| `?` | Toggle the gesture cheat sheet (replaces the preset grid in place) |
| Esc | Close the cheat sheet first; if it is not open, close the popup |

Pointer clicks (preset / noise / rain) move the keyboard cursor to that control, but the focus ring only appears after you use the arrow keys (pointer use hides it).

No global Hyprland binds — keyboard control only works while the popup is open.

## IPC

```bash
omarchy-shell brainwaves status
omarchy-shell brainwaves play alpha      # preset: delta theta alpha smr beta gamma focus breathe
omarchy-shell brainwaves stop            # stop tones + noise + rain
omarchy-shell brainwaves toggle          # mute all / restore (same as bar right-click)
omarchy-shell brainwaves noise           # toggle noise (or: noise on / noise off)
omarchy-shell brainwaves rain            # toggle rain (or: rain on / rain off)
omarchy-shell brainwaves volume 0.5      # master gain over tones + noise + rain
omarchy-shell brainwaves carrier 150     # carrier Hz (60–500); beat offset unchanged
omarchy-shell brainwaves mode isochronic # binaural | isochronic; no argument toggles
omarchy-shell brainwaves noisecolor pink # brown | pink | white | gray | mask | notch; no argument = next
omarchy-shell brainwaves maskfreq 4000   # mask/notch center, 2000–12000 Hz
omarchy-shell brainwaves timer 30        # fade out after 30 minutes (fractions ok); timer off cancels
omarchy-shell brainwaves reset           # every tunable back to defaults (preset and mix preserved)
omarchy-shell shell toggle utrumsit.brainwaves   # open / close the popup
```

Per-bed levels stay in the popup (oscilloscope / noise / rain scrubs).
`volume` on IPC is the master fader; it does not overwrite those scrubs.

## How it works

- `Service.qml` is the engine: one instance per shell. It starts a single
  Python generator only while tones, noise, or rain are sounding, and sends
  `STOP` when all three are off so the PipeWire stream disappears. If the
  generator exits with code 3 (the fade-out timer finished), it treats that as a
  normal stop and does not restart it.
- Exactly one PipeWire stream: `application.name=Brainwaves` /
  `media.name=Brainwaves` via `pw-play`. No MPRIS.
- `BarWidget.qml` is the bar label and the popup, one per monitor.
- `SineIcon.qml` tints `assets/SineWave.svg` at rest; while carrier-scrubbing it
  paints a canvas sine whose wavelength tracks Hz.
- `NoiseIcon.qml` / `RainIcon.qml` draw canvas marks (size follows volume
  while scrubbing).
- `VolumeScope.qml` / `Oscilloscope.qml` are the tone-volume control.
- `VertScrub.qml` handles vertical drags; the noise icon opts in to wheel and
  right-click color cycling.
- `Beats.js` is the preset table and config parsing.
- `binaural` is a small Python generator. In binaural mode, left = carrier,
  right = carrier + beat (default carrier 200 Hz); in isochronic mode both ears
  get the same pulsed carrier. Noise colors are built from stdlib filters
  (Paul Kellet pink filter, RBJ biquads for gray, mask, and notch). The rain PCM
  loop is mixed into the same stream. Fade in on start, fade out on stop. Live
  commands on stdin: `PRESET` / `VOICE` / `MODE` / `CARRIER` / `NOISE` /
  `RAIN` / `NOISEVOL` / `RAINVOL` / `VOLUME` / `TONES` / `NOISECOLOR` /
  `MASKFREQ` / `TIMER` / `STOP`.
- `assets/light-rain.mp3` is the rain bed (Moodist; see `THIRD_PARTY.md`).

Tests: `python3 -m unittest discover -s tests -p 'test_*.py'` (real rendered
PCM in `test_binaural.py`; rain-decode caps and player-pipe reliability in
`test_reliability.py`), `node tests/test_beats.js`, and
`node tests/test_service.js` (mocked Service.qml crash-backoff). QML syntax:
`/usr/lib/qt6/bin/qmllint *.qml`.

## Scientific Background & References

Brainwaves is a listening tool, not a medical device, and none of the presets
is a treatment. The research below is the background for the design choices;
results in this area are often small, mixed, or from pilot studies, and are
described that way here.

**Binaural beats, carrier frequency, and the fusion limit.** A binaural beat is
perceived only when the two tones are low enough and close enough in frequency;
above roughly 1000 Hz carriers, and for large frequency differences, the beat
disappears, and the strongest beats are heard with carriers of a few hundred Hz.
That is why the carrier defaults to 200 Hz and tops out at 500 Hz, and why
Gamma (40 Hz) is not rendered as a binaural beat.

- Oster G. Auditory beats in the brain. *Sci Am.* 1973;229(4):94-102. [PubMed 4727697](https://pubmed.ncbi.nlm.nih.gov/4727697/) · [doi:10.1038/scientificamerican1073-94](https://doi.org/10.1038/scientificamerican1073-94)
- Perrott DR, Nelson MA. Limits for the detection of binaural beats. *J Acoust Soc Am.* 1969;46(6):1477-1481. [PubMed 5361518](https://pubmed.ncbi.nlm.nih.gov/5361518/) · [doi:10.1121/1.1911890](https://doi.org/10.1121/1.1911890)

**Monaural / amplitude-modulated beats vs. binaural beats.** Schwarz and Taylor
recorded a 40 Hz steady-state response to binaural beats only with a low carrier
(about 400 Hz), and it was smaller than the response to the same beat presented
physically (monaural beat) in each ear. That supports using a physical 40 Hz
amplitude modulation, which also works on speakers, for Gamma. Engelbregt et al.
found 40 Hz binaural beats reduced false responses on a Flanker task, but found
no consistent 40 Hz EEG entrainment.

- Schwarz DWF, Taylor P. Human auditory steady state responses to binaural and monaural beats. *Clin Neurophysiol.* 2005;116(3):658-668. [PubMed 15721080](https://pubmed.ncbi.nlm.nih.gov/15721080/) · [doi:10.1016/j.clinph.2004.09.014](https://doi.org/10.1016/j.clinph.2004.09.014)
- Engelbregt H, Barmentlo M, Keeser D, Pogarell O, Deijen JB. Effects of binaural and monaural beat stimulation on attention and EEG. *Exp Brain Res.* 2021;239(9):2781-2791. [PubMed 34245340](https://pubmed.ncbi.nlm.nih.gov/34245340/) · [doi:10.1007/s00221-021-06155-z](https://doi.org/10.1007/s00221-021-06155-z)

**40 Hz gamma auditory stimulation.** Much of the 40 Hz work comes from animal
studies of sensory stimulation, such as Iaccarino et al. in mice. Human evidence
is still developing, so Gamma here is offered as a listening preset, not as a
health intervention.

- Iaccarino HF, Singer AC, Martorell AJ, et al. Gamma frequency entrainment attenuates amyloid load and modifies microglia. *Nature.* 2016;540(7632):230-235. [PubMed 27929004](https://pubmed.ncbi.nlm.nih.gov/27929004/) · [doi:10.1038/nature20587](https://doi.org/10.1038/nature20587)

**16 Hz beta-range amplitude modulation (Focus).** Woods et al. added amplitude
modulations to music and found that beta-range modulations helped sustained
attention more than other rates for participants with more ADHD symptoms. The
Focus preset applies a 16 Hz amplitude modulation to pink noise. (Two authors
were affiliated with Brain.fm, which produced the music used in that study.)

- Woods KJP, Sampaio G, James T, et al. Rapid modulation in music supports attention in listeners with attentional difficulties. *Commun Biol.* 2024;7:1376. [PubMed 39443657](https://pubmed.ncbi.nlm.nih.gov/39443657/) · [doi:10.1038/s42003-024-07026-3](https://doi.org/10.1038/s42003-024-07026-3)

**Tinnitus: partial masking and notched sound.** Sound therapy for tinnitus
includes background sound that partially or totally masks the tinnitus (Tyler
et al. found large individual differences and no significant difference between
approaches). Notched sound removes a band around the tinnitus pitch; Schad et
al. compared notched noise with matched narrowband noise and found improvement
in all groups, including placebo. Meta-analyses of tailor-made notched music
training have not shown a statistically significant effect on tinnitus handicap.
The `mask` and `notch` colors are simple versions of these ideas, with an
adjustable center frequency; they are not a clinical protocol.

- Tyler RS, Stocking C, Ji H, Witt S, Mancini PC. Tinnitus Activities Treatment with Total and Partial Masking. *J Am Acad Audiol.* 2021;32(8):501-509. [PubMed 34965596](https://pubmed.ncbi.nlm.nih.gov/34965596/) · [doi:10.1055/s-0041-1731698](https://doi.org/10.1055/s-0041-1731698)
- Schad ML, McMillan GP, Thielman EJ, et al. Comparison of acoustic therapies for tinnitus suppression: a preliminary trial. *Int J Audiol.* 2018;57(2):143-149. [PubMed 29022411](https://pubmed.ncbi.nlm.nih.gov/29022411/) · [doi:10.1080/14992027.2017.1385862](https://doi.org/10.1080/14992027.2017.1385862)
- Tavanai E, Rahimi V, Bandad M, Khalili ME, Fallahnezhad T. Efficacy of tailor-made notched music training (TMNMT) in the treatment of tinnitus: a systematic review and meta-analysis. *Eur Arch Otorhinolaryngol.* 2024;281(10):5033-5049. [PubMed 38847844](https://pubmed.ncbi.nlm.nih.gov/38847844/) · [doi:10.1007/s00405-024-08732-8](https://doi.org/10.1007/s00405-024-08732-8)

**0.1 Hz paced breathing (Breathe).** Breathing at about six breaths per minute
(0.1 Hz) is near the resonance frequency of the baroreflex, where heart-rate
oscillations are largest. The Breathe preset swells and fades a brown-noise bed
once every 10 seconds as a pacing cue.

- Lehrer PM, Vaschillo E, Vaschillo B. Resonant frequency biofeedback training to increase cardiac variability: rationale and manual for training. *Appl Psychophysiol Biofeedback.* 2000;25(3):177-191. [PubMed 10999236](https://pubmed.ncbi.nlm.nih.gov/10999236/) · [doi:10.1023/a:1009554825745](https://doi.org/10.1023/a:1009554825745)
- Sevoz-Couche C, Laborde S. Heart rate variability and slow-paced breathing: when coherence meets resonance. *Neurosci Biobehav Rev.* 2022;135:104576. [PubMed 35167847](https://pubmed.ncbi.nlm.nih.gov/35167847/) · [doi:10.1016/j.neubiorev.2022.104576](https://doi.org/10.1016/j.neubiorev.2022.104576)

**Noise for sleep, and the fade-out timer.** Broadband noise is widely used to
mask nighttime sounds, but the evidence is mixed. In a 2026 laboratory study in
*Sleep*, pink noise reduced REM sleep, and adding it to environmental noise
worsened sleep structure, while earplugs mitigated most of the noise effects.
The optional fade-out timer lets a bed play while falling asleep and then fade
out rather than run all night.

- Basner M, Smith MG, Cordoza M, et al. Efficacy of pink noise and earplugs for mitigating the effects of intermittent environmental noise exposure on sleep. *Sleep.* 2026;49(5):zsag001. [PubMed 41627391](https://pubmed.ncbi.nlm.nih.gov/41627391/) · [doi:10.1093/sleep/zsag001](https://doi.org/10.1093/sleep/zsag001)

## License

[MIT](LICENSE) © 2026 Callum Lees. Fork maintained by utrumsit.
