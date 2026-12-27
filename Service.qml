import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import "Beats.js" as Beats

// One generator process → one PipeWire stream (application.name=Brainwaves).
// Tones, brown noise, and rain are mixed inside Python. No mpv / MPRIS.
// Process starts only while something is sounding; STOP tears it down.
Item {
  id: root

  property var shell: null
  property var manifest: null

  readonly property string pluginId: "utrumsit.brainwaves"
  readonly property string sourceDir: {
    if (manifest && manifest.__sourceDir)
      return String(manifest.__sourceDir).replace(/^file:\/\//, "").replace(/\/$/, "")
    return decodeURIComponent(String(Qt.resolvedUrl(".")).replace(/^file:\/\//, "")).replace(/\/$/, "")
  }
  readonly property string generatorPath: sourceDir + "/binaural"

  readonly property var entry: Beats.findEntry(shell ? shell.shellConfig : null, pluginId)
  readonly property var config: Beats.config(entry)
  readonly property var presets: Beats.PRESETS
  property real carrierHz: Beats.DEFAULT_CARRIER

  property string presetId: "alpha"
  property string toneMode: "binaural"
  property bool noise: false
  property bool rain: false
  property bool playing: false
  property bool noiseLive: false
  property bool rainLive: false
  property real volume: 1
  // Last audible tone level before Space/click mute (never 50%-reset).
  property real volumeSnap: 1
  property real noiseVolume: 1
  property real noiseVolumeSnap: 1
  property real rainVolume: 1
  property real rainVolumeSnap: 1
  property real masterVolume: 1
  property bool hydrated: false
  // Noise bed color + mask/notch center (persisted, validated by config).
  property string noiseColor: Beats.DEFAULT_NOISE_COLOR
  property real maskFreq: Beats.DEFAULT_MASK_FREQ
  // Fade-out timer in minutes (0 = off). Session-only: never persisted, so
  // a stale timer cannot fire after a restart.
  property real timerMinutes: 0
  // Hard cap on the fade-out timer: 24 h, matching the generator's
  // MAX_TIMER_MINUTES. A finite value above it is clamped, never armed.
  readonly property int maxTimerMinutes: 1440
  // True while a TIMER is armed and the UI has not STOPped since; the
  // generator exits with code 3 when the timer expires (see onExited).
  property bool timerArmed: false
  // Generator crash backoff: a generator that dies while audio is
  // requested is retried with growing delay (500ms, 1s, 2s, 4s). After
  // maxGeneratorRetries consecutive failures the service gives up and
  // cleanly clears the audio state instead of respawning forever. The
  // streak resets once a generator stays alive long enough to count as
  // healthy (stabilityTimer) or on an explicit user action.
  property int generatorRetries: 0
  readonly property int maxGeneratorRetries: 4
  // Moodist light-rain.mp3 — decoded once by the generator to PCM cache.
  readonly property string rainFile: sourceDir + "/assets/light-rain.mp3"

  // Snapshot for bar right-click master mute / restore.
  property bool muted: false
  property bool snapPlaying: false
  property bool snapNoise: false
  property bool snapRain: false

  readonly property var preset: Beats.resolvePreset(presetId)
  readonly property string presetName: preset ? preset.name : "Brainwaves"
  readonly property string effect: preset ? preset.effect : ""
  readonly property real beatHz: preset ? preset.beat : 10
  readonly property string beatText: Beats.beatLabel(beatHz)
  readonly property string statusLabel: playing ? presetName : "Brainwaves"
  readonly property bool sounding: playing || noiseLive || rainLive
  readonly property string presetVoice: Beats.presetKind(preset)

  // The generator command that arms this preset: a voice preset sends its
  // name, a tones preset sends the beat rate.
  function presetCommand(p) {
    var kind = Beats.presetKind(p)
    if (kind === "focus" || kind === "breathe") return "PRESET " + kind
    return "PRESET " + (p && p.beat !== undefined ? p.beat : 10)
  }

  function persist() {
    var current = { id: pluginId }
    for (var existing in (entry || {})) if (existing !== "id") current[existing] = entry[existing]
    current.preset = presetId
    current.noise = noise
    current.rain = rain
    current.volume = volume
    current.noiseVolume = noiseVolume
    current.rainVolume = rainVolume
    current.masterVolume = masterVolume
    current.carrier = carrierHz
    current.mode = toneMode
    current.noiseColor = noiseColor
    current.maskFreq = maskFreq
    if (shell && typeof shell.updateEntryInline === "function")
      shell.updateEntryInline(pluginId, current)
  }

  function schedulePersist() {
    persistTimer.restart()
  }

  function hydrate() {
    if (hydrated) return
    hydrated = true
    presetId = config.preset
    noise = config.noise
    rain = config.rain
    volume = config.volume
    volumeSnap = volume > 0.001 ? volume : 1
    noiseVolume = config.noiseVolume
    noiseVolumeSnap = noiseVolume > 0.001 ? noiseVolume : 1
    rainVolume = config.rainVolume
    rainVolumeSnap = rainVolume > 0.001 ? rainVolume : 1
    masterVolume = config.masterVolume
    carrierHz = config.carrier
    toneMode = config.mode
    noiseColor = config.noiseColor
    maskFreq = config.maskFreq
    // Do not warm-start the generator — no stream until something sounds.
  }

  function generatorArgs() {
    var p = Beats.resolvePreset(presetId)
    return [
      "python3", generatorPath,
      "--carrier", String(carrierHz),
      "--beat", String(p.beat),
      "--no-noise",
      "--no-tones",
      "--rain-file", rainFile
    ]
  }

  function ensureGenerator() {
    // A crash retry is pending: passive updates (tell(), volume syncs)
    // must not bypass the backoff and start the generator early. Explicit
    // user actions go through userStartGenerator(), which cancels the
    // pending retry.
    if (retryTimer.running) return
    if (player.running) return
    if (!(playing || noiseLive || rainLive)) return
    player.command = generatorArgs()
    player.running = true
  }

  // Explicit user action (play/toggle/bed-on/unmute): cancel a pending
  // crash retry and start immediately, with a fresh backoff streak.
  function userStartGenerator() {
    retryTimer.stop()
    generatorRetries = 0
    ensureGenerator()
  }

  // Next crash respawn with exponential backoff: 500ms, 1s, 2s, 4s.
  // Past the cap, stop respawning and cleanly tear the audio state down.
  function scheduleGeneratorRetry() {
    if (generatorRetries >= maxGeneratorRetries) {
      giveUpOnGenerator()
      return
    }
    retryTimer.interval = 500 * Math.pow(2, generatorRetries)
    generatorRetries += 1
    retryTimer.restart()
  }

  function giveUpOnGenerator() {
    retryTimer.stop()
    stabilityTimer.stop()
    generatorRetries = 0
    playing = false
    noiseLive = false
    rainLive = false
    timerArmed = false
    timerMinutes = 0
    muted = false
    snapPlaying = false
    snapNoise = false
    snapRain = false
    console.warn("Brainwaves: generator kept failing to stay alive; "
                 + "gave up after " + maxGeneratorRetries + " retries")
  }

  // User stopping or muting everything cancels a pending crash retry.
  function cancelGeneratorRetry() {
    retryTimer.stop()
  }

  function tell(line) {
    if (!player.running) {
      if (!(playing || noiseLive || rainLive)) return
      ensureGenerator()
    }
    if (!player.running) return
    var parts = String(line).split("\n")
    for (var i = 0; i < parts.length; i++) {
      if (parts[i].length) player.write(parts[i] + "\n")
    }
  }

  function shutdownIfIdle() {
    if (playing || noiseLive || rainLive) return
    // Nothing is sounding any more: drop a pending crash retry before the
    // early return below. The generator may already be gone (the crash is
    // what armed the retry), so returning here must not leave the timer
    // running — it would respawn a generator for a mix the user just
    // silenced. Beds still sounding keep their retry (guarded above).
    cancelGeneratorRetry()
    if (!player.running) return
    // A user-initiated stop cancels any armed fade-out timer.
    timerArmed = false
    // Fade beds/tones then STOP so the PipeWire stream disappears.
    player.write("TONES off\nNOISE off\nRAIN off\nSTOP\n")
  }

  function applyNoiseLive(on) {
    noiseLive = !!on
    if (noiseLive) {
      userStartGenerator()
      tell("NOISE on\n")
      tell("NOISEVOL " + noiseGain() + "\n")
    } else {
      if (player.running) tell("NOISE off\n")
      shutdownIfIdle()
    }
  }

  function applyRainLive(on) {
    rainLive = !!on
    if (rainLive) {
      userStartGenerator()
      tell("RAIN on\n")
      tell("RAINVOL " + rainGain() + "\n")
    } else {
      if (player.running) tell("RAIN off\n")
      shutdownIfIdle()
    }
  }

  function stopTones() {
    if (!playing) return
    playing = false
    if (player.running) tell("TONES off\n")
    shutdownIfIdle()
  }

  function startPlayer(nextPreset) {
    var p = Beats.resolvePreset(nextPreset || presetId)
    var wasPlaying = playing
    muted = false
    presetId = p.id
    playing = true
    schedulePersist()
    userStartGenerator()
    if (wasPlaying) {
      tell(presetCommand(p) + "\n")
      return
    }
    // Tones only — never touch rain/noise.
    tell(presetCommand(p) + "\nTONES on\n")
    tell("VOLUME " + toneGain() + "\n")
  }

  function play(id) {
    var p = Beats.resolvePreset(id)
    if (playing && p.id === presetId) {
      stopTones()
      return
    }
    startPlayer(p.id)
  }

  function stop() {
    // Hard stop: all three off. Does not snapshot for right-click restore.
    muted = false
    snapPlaying = false
    snapNoise = false
    snapRain = false
    playing = false
    noiseLive = false
    rainLive = false
    timerArmed = false
    cancelGeneratorRetry()
    if (player.running)
      player.write("TONES off\nNOISE off\nRAIN off\nSTOP\n")
  }

  function muteAll() {
    if (muted) return
    snapPlaying = playing
    snapNoise = noiseLive
    snapRain = rainLive
    muted = true
    playing = false
    noiseLive = false
    rainLive = false
    timerArmed = false
    cancelGeneratorRetry()
    if (player.running)
      player.write("TONES off\nNOISE off\nRAIN off\nSTOP\n")
  }

  function unmuteAll() {
    if (!muted) return
    muted = false
    if (snapPlaying) {
      var p = Beats.resolvePreset(presetId)
      playing = true
      userStartGenerator()
      tell(presetCommand(p) + "\nTONES on\n")
      tell("VOLUME " + toneGain() + "\n")
    }
    applyNoiseLive(snapNoise)
    applyRainLive(snapRain)
  }

  // Bar right-click: only control that affects all three elements.
  function toggle() {
    if (muted) unmuteAll()
    else if (sounding) muteAll()
    // Nothing audible and not muted → no-op (do not auto-start a mix).
  }

  function setNoise(value) {
    muted = false
    applyNoiseLive(!!value)
    noise = noiseLive
    schedulePersist()
  }

  // Space/tap: on/off only. Level stays put (restore snap only if it was 0%).
  function toggleNoise() {
    if (noiseLive) {
      setNoise(false)
      return
    }
    if (noiseVolume <= 0.001)
      setNoiseVolume(noiseVolumeSnap > 0.001 ? noiseVolumeSnap : 1)
    setNoise(true)
  }

  function toneGain() {
    return Math.max(0, Math.min(1, volume * masterVolume))
  }

  function noiseGain() {
    return Math.max(0, Math.min(1, noiseVolume * masterVolume))
  }

  function rainGain() {
    return Math.max(0, Math.min(1, rainVolume * masterVolume))
  }

  function applyAllVolumes() {
    tell("VOLUME " + toneGain() + "\n")
    tell("NOISEVOL " + noiseGain() + "\n")
    tell("RAINVOL " + rainGain() + "\n")
  }

  // Oscilloscope: tones only (still scaled by masterVolume).
  // Drag / Shift-nudge implies intent to hear it — arm tones.
  function setVolume(value) {
    var next = Beats.clampVolume(value, volume)
    if (Math.abs(next - volume) < 0.001) return
    volume = next
    if (next > 0.001) volumeSnap = next
    schedulePersist()
    tell("VOLUME " + toneGain() + "\n")
    // 0% means off — stop tones; any audible level arms them.
    if (next <= 0.001) stopTones()
    else ensureTonesPlaying()
  }

  // Space / tap on carrier or amplitude: tones on/off. Level/Hz unchanged.
  // On starts last preset, or Delta on first run.
  function toggleTones() {
    if (playing) {
      stopTones()
      return
    }
    ensureTonesPlaying()
  }

  function ensureTonesPlaying() {
    if (playing) return
    startPlayer(presetId)
  }

  // Hero sine scrub: carrier Hz (both ears move; beat offset unchanged).
  // Drag / Shift-nudge arms tones.
  function setCarrier(hz) {
    var next = Beats.clampCarrier(hz, carrierHz)
    if (Math.abs(next - carrierHz) < 0.01) return
    carrierHz = next
    schedulePersist()
    tell("CARRIER " + carrierHz + "\n")
    ensureTonesPlaying()
  }

  // IPC volume: master gain over tones + noise + rain.
  function setMasterVolume(value) {
    var next = Beats.clampVolume(value, masterVolume)
    if (Math.abs(next - masterVolume) < 0.001) return
    masterVolume = next
    schedulePersist()
    applyAllVolumes()
  }

  // Drag / Shift-nudge sets level and arms the bed (Space still toggles off).
  function setNoiseVolume(value) {
    var next = Beats.clampVolume(value, noiseVolume)
    if (Math.abs(next - noiseVolume) < 0.001) return
    noiseVolume = next
    if (next > 0.001) noiseVolumeSnap = next
    schedulePersist()
    tell("NOISEVOL " + noiseGain() + "\n")
    // 0% deactivates; any audible level arms.
    if (next <= 0.001) {
      if (noiseLive) setNoise(false)
    } else if (!noiseLive) {
      setNoise(true)
    }
  }

  function setRainVolume(value) {
    var next = Beats.clampVolume(value, rainVolume)
    if (Math.abs(next - rainVolume) < 0.001) return
    rainVolume = next
    if (next > 0.001) rainVolumeSnap = next
    schedulePersist()
    tell("RAINVOL " + rainGain() + "\n")
    if (next <= 0.001) {
      if (rainLive) setRain(false)
    } else if (!rainLive) {
      setRain(true)
    }
  }

  function setRain(value) {
    muted = false
    applyRainLive(!!value)
    rain = rainLive
    schedulePersist()
  }

  // Tone rendering mode: binaural (L/R offset, headphones) or isochronic
  // (pulsed carrier, speakers ok). Sent to the generator only while it is
  // running; onStarted replays MODE whenever a generator starts.
  function setMode(value) {
    var v = String(value || "").toLowerCase()
    if (v !== "binaural" && v !== "isochronic") return
    if (v === toneMode) return
    toneMode = v
    schedulePersist()
    tell("MODE " + toneMode + "\n")
  }

  function toggleMode() {
    setMode(toneMode === "binaural" ? "isochronic" : "binaural")
  }

  // Noise bed color: cycle through the six loudness-matched colors, or set
  // one directly. Unknown names are ignored (Beats.noiseColor validates).
  function cycleNoiseColor(step) {
    setNoiseColor(Beats.nextNoiseColor(noiseColor, step))
  }

  function setNoiseColor(name) {
    var v = Beats.noiseColor(name)
    if (v === noiseColor) return
    noiseColor = v
    schedulePersist()
    tell("NOISECOLOR " + noiseColor + "\n")
  }

  // Mask/notch center frequency: 500 Hz steps, clamped to 2000–12000.
  function nudgeMaskFreq(steps) {
    var n = Number(steps)
    if (!isFinite(n) || n === 0) return
    setMaskFreq(maskFreq + n * Beats.MASK_FREQ_STEP)
  }

  function setMaskFreq(value) {
    var next = Beats.clampMaskFreq(value, maskFreq)
    if (Math.abs(next - maskFreq) < 0.01) return
    maskFreq = next
    schedulePersist()
    tell("MASKFREQ " + maskFreq + "\n")
  }

  // Fade-out timer: minutes (fractional ok) or "off"/0 to cancel. Finite
  // values above maxTimerMinutes (24 h) are clamped to the cap; non-finite
  // or negative input is ignored and leaves any existing timer unchanged.
  // The generator fades the whole mix over the final 30 s and exits with
  // code 3 when it completes; onExited treats that as a normal stop. A new
  // timer replaces the old one; cancelling mid-fade restores the level.
  function setTimer(value) {
    var s = String(value === undefined || value === null ? "" : value).trim().toLowerCase()
    if (s === "off" || s === "none" || s === "0" || s === "0.0") {
      timerMinutes = 0
      timerArmed = false
      if (player.running) tell("TIMER off\n")
      return
    }
    var m = Number(s)
    if (!isFinite(m) || m <= 0) return
    if (m > maxTimerMinutes) m = maxTimerMinutes
    timerMinutes = m
    timerArmed = true
    if (player.running) tell("TIMER " + m + "\n")
  }

  function toggleRain() {
    if (rainLive) {
      setRain(false)
      return
    }
    if (rainVolume <= 0.001)
      setRainVolume(rainVolumeSnap > 0.001 ? rainVolumeSnap : 1)
    setRain(true)
  }

  // Panic button (help sheet + IPC `reset`): every user-tunable parameter
  // goes back to its Beats.js default. Properties are assigned directly —
  // the volume/carrier setters would arm and start audio, which a reset
  // must never do. The selected preset and the currently playing mix are
  // preserved; a stopped, unmuted service stays stopped.
  function resetDefaults() {
    // Hydrate first so a later hydration cannot overwrite the reset.
    hydrate()
    var wasMuted = muted

    // A fresh failure streak: the next crash gets the full backoff
    // budget again. A pending retry is left alone — the mix (if any) is
    // preserved and should keep playing; reset never starts a stopped
    // service on its own.
    generatorRetries = 0

    // Cancel any armed fade-out timer.
    timerMinutes = 0
    timerArmed = false

    carrierHz = Beats.DEFAULT_CARRIER
    toneMode = Beats.DEFAULT_MODE
    noiseColor = Beats.DEFAULT_NOISE_COLOR
    maskFreq = Beats.DEFAULT_MASK_FREQ
    volume = Beats.DEFAULT_VOLUME
    volumeSnap = 1
    noiseVolume = Beats.DEFAULT_VOLUME
    noiseVolumeSnap = 1
    rainVolume = Beats.DEFAULT_VOLUME
    rainVolumeSnap = 1
    masterVolume = Beats.DEFAULT_VOLUME

    // Retune a running generator in place; never start one.
    if (player.running) {
      tell("CARRIER " + carrierHz + "\n")
      tell("MODE " + toneMode + "\n")
      tell("NOISECOLOR " + noiseColor + "\n")
      tell("MASKFREQ " + maskFreq + "\n")
      tell("VOLUME " + toneGain() + "\n")
      tell("NOISEVOL " + noiseGain() + "\n")
      tell("RAINVOL " + rainGain() + "\n")
      tell("TIMER off\n")
    }

    // Muted: restore the pre-mute mix at the new defaults via the existing
    // unmuteAll behavior, then drop the stale mute snapshots.
    if (wasMuted) unmuteAll()
    snapPlaying = false
    snapNoise = false
    snapRain = false

    // Persist now — a pending debounced write must not drift back.
    persistTimer.stop()
    persist()
  }

  function statusJson() {
    return JSON.stringify({
      playing: playing,
      preset: presetId,
      name: presetName,
      effect: effect,
      beat: beatHz,
      carrier: carrierHz,
      mode: toneMode,
      voice: presetVoice,
      noise: noiseLive,
      rain: rainLive,
      noiseColor: noiseColor,
      maskFreq: maskFreq,
      timer: timerMinutes,
      muted: muted,
      noisePref: noise,
      rainPref: rain,
      volume: Math.round(volume * 100),
      noiseVolume: Math.round(noiseVolume * 100),
      rainVolume: Math.round(rainVolume * 100),
      masterVolume: Math.round(masterVolume * 100),
      // Binaural beats need headphones; isochronic mode works on speakers.
      headphones: toneMode === "binaural"
    })
  }

  Timer {
    id: persistTimer
    interval: 400
    repeat: false
    onTriggered: root.persist()
  }

  // Crash-respawn backoff timer (see scheduleGeneratorRetry).
  Timer {
    id: retryTimer
    interval: 500
    repeat: false
    onTriggered: root.ensureGenerator()
  }

  // A generator that stays alive this long counts as healthy: reset the
  // consecutive-failure streak so a later crash gets the full backoff
  // budget again.
  Timer {
    id: stabilityTimer
    interval: 8000
    repeat: false
    onTriggered: root.generatorRetries = 0
  }

  Component.onCompleted: hydrate()

  Process {
    id: player
    stdinEnabled: true
    onStarted: {
      // Watch this run for health: surviving stabilityTimer resets the
      // consecutive-failure streak.
      stabilityTimer.restart()
      player.write("VOLUME " + root.toneGain() + "\n")
      player.write("NOISEVOL " + root.noiseGain() + "\n")
      player.write("RAINVOL " + root.rainGain() + "\n")
      player.write("CARRIER " + root.carrierHz + "\n")
      player.write("MODE " + root.toneMode + "\n")
      player.write("NOISECOLOR " + root.noiseColor + "\n")
      player.write("MASKFREQ " + root.maskFreq + "\n")
      if (root.timerArmed && root.timerMinutes > 0)
        player.write("TIMER " + root.timerMinutes + "\n")
      player.write("NOISE " + (root.noiseLive ? "on" : "off") + "\n")
      player.write("RAIN " + (root.rainLive ? "on" : "off") + "\n")
      if (root.playing) {
        var p = Beats.resolvePreset(root.presetId)
        player.write(root.presetCommand(p) + "\n")
        player.write("TONES on\n")
      } else {
        player.write("TONES off\n")
      }
    }
    onExited: function(exitCode) {
      // The process is gone: stop watching its health.
      stabilityTimer.stop()
      // Exit code 3: the fade-out TIMER expired — a deliberate, clean
      // stop. Clear the bed state, reset the failure streak, and do NOT
      // respawn.
      if (exitCode === 3) {
        root.generatorRetries = 0
        root.timerArmed = false
        root.timerMinutes = 0
        root.muted = false
        root.snapPlaying = false
        root.snapNoise = false
        root.snapRain = false
        root.playing = false
        root.noiseLive = false
        root.rainLive = false
        return
      }
      // Any other exit: retry with backoff only if something still needs
      // audio (crash). Past the retry cap this gives up cleanly instead
      // of respawning forever.
      if (root.playing || root.noiseLive || root.rainLive)
        root.scheduleGeneratorRetry()
    }
  }

  IpcHandler {
    target: "brainwaves"

    function status(): string { return root.statusJson() }
    function play(id: string): string { root.play(id); return root.statusJson() }
    // Alias kept for sessions that still call `beat` after the 1.5.x rename.
    function beat(id: string): string { root.play(id); return root.statusJson() }
    function stop(): string { root.stop(); return root.statusJson() }
    function toggle(): string { root.toggle(); return root.statusJson() }
    function noise(value: string): string {
      var v = String(value || "").toLowerCase()
      if (v === "on" || v === "true" || v === "1") root.setNoise(true)
      else if (v === "off" || v === "false" || v === "0") root.setNoise(false)
      else root.toggleNoise()
      return root.statusJson()
    }
    function rain(value: string): string {
      var v = String(value || "").toLowerCase()
      if (v === "on" || v === "true" || v === "1") root.setRain(true)
      else if (v === "off" || v === "false" || v === "0") root.setRain(false)
      else root.toggleRain()
      return root.statusJson()
    }
    // Master gain over tones + noise + rain (per-bed levels stay as set in the UI).
    function volume(value: string): string {
      if (value !== undefined && value !== null && String(value).length)
        root.setMasterVolume(value)
      return root.statusJson()
    }
    // Carrier Hz (Hemi-Sync band); both ears move, beat offset unchanged.
    function carrier(value: string): string {
      if (value !== undefined && value !== null && String(value).length)
        root.setCarrier(value)
      return root.statusJson()
    }
    // Tone mode: binaural|isochronic; empty/unknown toggles.
    function mode(value: string): string {
      var v = String(value || "").toLowerCase()
      if (v === "binaural" || v === "isochronic") root.setMode(v)
      else root.toggleMode()
      return root.statusJson()
    }
    // Noise bed color: brown|pink|white|gray|mask|notch; empty/next cycles.
    function noisecolor(value: string): string {
      var v = String(value || "").toLowerCase()
      if (v === "" || v === "next" || v === "cycle") root.cycleNoiseColor(1)
      else if (Beats.NOISE_COLORS.indexOf(v) >= 0) root.setNoiseColor(v)
      return root.statusJson()
    }
    // Mask/notch center frequency in Hz (clamped 2000–12000).
    function maskfreq(value: string): string {
      if (value !== undefined && value !== null && String(value).length)
        root.setMaskFreq(value)
      return root.statusJson()
    }
    // Fade-out timer: minutes (fractional ok) or "off"/0 to cancel.
    function timer(value: string): string {
      root.setTimer(value)
      return root.statusJson()
    }
    // Reset every tunable parameter to its default (help sheet button).
    // Preset and the current mix are preserved; a stopped service stays stopped.
    function reset(): string { root.resetDefaults(); return root.statusJson() }
  }
}
