.pragma library

// Pure logic for the binaural plugin. No Qt objects so it can be
// unit-tested with plain node.

// Carrier scrub band. Default/reset is 200 Hz; drag covers 60–500.
var DEFAULT_CARRIER = 200
var MIN_CARRIER = 60
var MAX_CARRIER = 500
// Back-compat alias for older tests / call sites.
var CARRIER_HZ = DEFAULT_CARRIER

var DEFAULT_PRESET = "delta"
var DEFAULT_NOISE = true
var DEFAULT_VOLUME = 1
var DEFAULT_MODE = "binaural"

// Noise bed colors — every color is loudness-matched to brown in the
// generator; the UI only ever sends the name.
var NOISE_COLORS = ["brown", "pink", "white", "gray", "mask", "notch"]
var DEFAULT_NOISE_COLOR = "brown"
// Mask/notch center frequency band and nudge step (Hz).
var DEFAULT_MASK_FREQ = 6000
var MIN_MASK_FREQ = 2000
var MAX_MASK_FREQ = 12000
var MASK_FREQ_STEP = 500

// Row-major for a 2-column x 4-row grid. kind: "tones" (binaural /
// isochronic beats), "focus" (16 Hz AM pink noise) or "breathe"
// (0.1 Hz ocean swell); the voices replace the tones.
var PRESETS = [
  { id: "delta", name: "Delta", effect: "Deep rest",      beat: 2,   kind: "tones" },
  { id: "theta", name: "Theta", effect: "Wind down",       beat: 6,   kind: "tones" },
  { id: "alpha", name: "Alpha", effect: "Creative work",   beat: 10,  kind: "tones" },
  { id: "smr",   name: "SMR",   effect: "Calm focus",      beat: 14,  kind: "tones" },
  { id: "beta",  name: "Beta",  effect: "Problem solving", beat: 20,  kind: "tones" },
  { id: "gamma", name: "Gamma", effect: "Peak Focus",      beat: 40,  kind: "tones" },
  { id: "focus",   name: "Focus",   effect: "Steady attention", beat: 16,  kind: "focus" },
  { id: "breathe", name: "Breathe", effect: "Slow breathing",   beat: 0.1, kind: "breathe" }
]

function findEntry(shellConfig, id) {
  if (!shellConfig) return null
  var layout = shellConfig.bar && shellConfig.bar.layout
  if (layout) {
    for (var section in layout) {
      var list = layout[section]
      if (!Array.isArray(list)) continue
      for (var i = 0; i < list.length; i++) {
        if (list[i] && list[i].id === id) return list[i]
      }
    }
  }
  var plugins = shellConfig.plugins
  if (Array.isArray(plugins)) {
    for (var j = 0; j < plugins.length; j++) {
      if (plugins[j] && plugins[j].id === id) return plugins[j]
    }
  }
  return null
}

// Config strings arrive from the shell in mixed case / with stray
// whitespace. Recognized spellings are trimmed and lowercased; anything
// else keeps the previous behavior (unrecognized strings are true).
function bool(value, fallback) {
  if (value === undefined || value === null) return fallback
  if (typeof value === "string") {
    var s = value.trim().toLowerCase()
    if (s === "false" || s === "0" || s === "off" || s === "no") return false
    if (s === "true" || s === "1" || s === "on" || s === "yes") return true
    return true
  }
  return !!value
}

function clampVolume(value, fallback) {
  if (fallback === undefined) fallback = DEFAULT_VOLUME
  if (value === undefined || value === null || value === "") return fallback
  var n = Number(value)
  if (!isFinite(n)) return fallback
  // Config may use 0–100 percent. Values just above 1 (e.g. 1.05 from a
  // +5% keyboard nudge) must clamp to full — not be read as 1.05%.
  if (n > 1) {
    if (n >= 2 && n <= 100) n = n / 100
    else n = 1
  }
  if (n < 0) n = 0
  if (n > 1) n = 1
  return n
}

function clampCarrier(value, fallback) {
  if (fallback === undefined) fallback = DEFAULT_CARRIER
  if (value === undefined || value === null || value === "") return fallback
  var n = Number(value)
  if (!isFinite(n)) return fallback
  if (n < MIN_CARRIER) n = MIN_CARRIER
  if (n > MAX_CARRIER) n = MAX_CARRIER
  return n
}

function levelFromCarrier(hz) {
  var c = clampCarrier(hz)
  return (c - MIN_CARRIER) / (MAX_CARRIER - MIN_CARRIER)
}

function carrierFromLevel(t) {
  var x = Number(t)
  if (!isFinite(x)) x = levelFromCarrier(DEFAULT_CARRIER)
  if (x < 0) x = 0
  if (x > 1) x = 1
  return clampCarrier(MIN_CARRIER + x * (MAX_CARRIER - MIN_CARRIER))
}

function presetById(id) {
  var key = String(id || "")
  for (var i = 0; i < PRESETS.length; i++) {
    if (PRESETS[i].id === key) return PRESETS[i]
  }
  return null
}

// Tone mode: only binaural|isochronic are accepted; anything else
// (missing, empty, typo) falls back to the default.
function toneMode(value) {
  var v = String(value === undefined || value === null ? "" : value).toLowerCase()
  if (v === "binaural" || v === "isochronic") return v
  return DEFAULT_MODE
}

// Noise bed color: only the six known names are accepted; anything else
// falls back to the default.
function noiseColor(value) {
  var v = String(value === undefined || value === null ? "" : value).toLowerCase()
  for (var i = 0; i < NOISE_COLORS.length; i++) {
    if (NOISE_COLORS[i] === v) return v
  }
  return DEFAULT_NOISE_COLOR
}

function clampMaskFreq(value, fallback) {
  if (fallback === undefined) fallback = DEFAULT_MASK_FREQ
  if (value === undefined || value === null || value === "") return fallback
  var n = Number(value)
  if (!isFinite(n)) return fallback
  if (n < MIN_MASK_FREQ) n = MIN_MASK_FREQ
  if (n > MAX_MASK_FREQ) n = MAX_MASK_FREQ
  return n
}

// Cycle position in NOISE_COLORS; wraps in both directions.
function nextNoiseColor(current, step) {
  var n = NOISE_COLORS.length
  var idx = -1
  for (var i = 0; i < n; i++) {
    if (NOISE_COLORS[i] === current) { idx = i; break }
  }
  if (idx < 0) idx = 0
  var s = Number(step)
  if (!isFinite(s)) s = 1
  var next = (((idx + Math.round(s)) % n) + n) % n
  return NOISE_COLORS[next]
}

// The generator voice a preset maps to ("tones", "focus", "breathe").
function presetKind(preset) {
  var kind = preset && preset.kind ? String(preset.kind) : "tones"
  return (kind === "focus" || kind === "breathe") ? kind : "tones"
}

function defaultPreset() {
  return presetById(DEFAULT_PRESET) || PRESETS[0]
}

function resolvePreset(id) {
  return presetById(id) || defaultPreset()
}

function beatLabel(hz) {
  var n = Number(hz)
  if (!isFinite(n)) return ""
  var rounded = Math.round(n * 100) / 100
  if (rounded === Math.round(rounded)) return String(Math.round(rounded)) + " Hz"
  return String(rounded) + " Hz"
}

function column(presets, side) {
  var list = Array.isArray(presets) ? presets : PRESETS
  var out = []
  var want = side === 1 ? 1 : 0
  for (var i = 0; i < list.length; i++) {
    if (i % 2 === want) out.push(list[i])
  }
  return out
}

function config(entry) {
  var e = entry || {}
  var preset = resolvePreset(e.preset)
  return {
    preset: preset.id,
    noise: bool(e.noise, DEFAULT_NOISE),
    rain: bool(e.rain, false),
    volume: clampVolume(e.volume, DEFAULT_VOLUME),
    noiseVolume: clampVolume(e.noiseVolume, DEFAULT_VOLUME),
    rainVolume: clampVolume(e.rainVolume, DEFAULT_VOLUME),
    masterVolume: clampVolume(e.masterVolume, DEFAULT_VOLUME),
    carrier: clampCarrier(e.carrier, DEFAULT_CARRIER),
    mode: toneMode(e.mode),
    noiseColor: noiseColor(e.noiseColor),
    maskFreq: clampMaskFreq(e.maskFreq, DEFAULT_MASK_FREQ)
  }
}
