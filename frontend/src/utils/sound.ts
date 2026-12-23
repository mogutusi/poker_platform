// Table sound effects. Recorded clips live in public/sounds (check, bet, fold, flop, turn/river card,
// hole-card deal; trimmed so each starts on its first sample). They're decoded once into Web Audio
// buffers; until a clip has loaded, or if it fails to, the synthesized version below plays instead.
// All-in, winning a pot and "your turn" are still synthesized.
//
// Browsers only let a page make sound after the user has interacted with it, so the context is
// created lazily and resumed on the first click/key. Everything here fails silently: no sound is
// never an error. Volume (0–1) and mute are remembered per browser ("poker.volume", "poker.sound").
// Every sound goes through one master gain node, so the volume slider scales all of them.

let ctx: AudioContext | null = null
let noise: AudioBuffer | null = null
let master: GainNode | null = null
let enabled = true
let volume = 0.8

try {
  if (typeof localStorage !== "undefined") {
    enabled = localStorage.getItem("poker.sound") !== "0"
    const v = Number(localStorage.getItem("poker.volume"))
    if (localStorage.getItem("poker.volume") !== null && Number.isFinite(v)) volume = Math.min(1, Math.max(0, v))
  }
} catch {
  /* storage blocked: defaults */
}

/** Where every sound connects: the master volume node (created with the context). */
function out(ac: AudioContext): AudioNode {
  if (!master) {
    master = ac.createGain()
    master.gain.value = volume
    master.connect(ac.destination)
  }
  return master
}

function audio(): AudioContext | null {
  if (typeof window === "undefined") return null
  try {
    if (!ctx) {
      const AC = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
      if (!AC) return null
      ctx = new AC()
      const len = Math.floor(ctx.sampleRate * 0.5)
      noise = ctx.createBuffer(1, len, ctx.sampleRate)
      const d = noise.getChannelData(0)
      for (let i = 0; i < len; i++) d[i] = Math.random() * 2 - 1
    }
    if (ctx.state === "suspended") void ctx.resume().catch(() => {})
    loadClips(ctx)
    return ctx
  } catch {
    return null
  }
}

if (typeof window !== "undefined") {
  const unlock = () => {
    audio()
    window.removeEventListener("pointerdown", unlock)
    window.removeEventListener("keydown", unlock)
  }
  window.addEventListener("pointerdown", unlock)
  window.addEventListener("keydown", unlock)
}

// ── Recorded clips ──
type Clip = "check" | "bet" | "fold" | "flop" | "card" | "deal"
/** Relative loudness after the files were peak-normalized: cards and checks sit under chips. */
const CLIP_GAIN: Record<Clip, number> = { check: 0.55, bet: 0.6, fold: 0.5, flop: 0.6, card: 0.55, deal: 0.5 }
const clips: Partial<Record<Clip, AudioBuffer>> = {}
let clipsRequested = false

function loadClips(ac: AudioContext) {
  if (clipsRequested) return
  clipsRequested = true
  for (const name of Object.keys(CLIP_GAIN) as Clip[]) {
    fetch(`/sounds/${name}.mp3`)
      .then((r) => (r.ok ? r.arrayBuffer() : Promise.reject(new Error(String(r.status)))))
      .then((data) => ac.decodeAudioData(data))
      .then((buf) => {
        clips[name] = buf
      })
      .catch(() => {
        /* missing or undecodable: the synthesized fallback keeps playing */
      })
  }
}

/** Play a recorded clip; returns false if it isn't loaded (caller falls back to synthesis). */
function playClip(name: Clip, gain = 1): boolean {
  const ac = ready()
  const buf = clips[name]
  if (!ac || !buf) return false
  const src = ac.createBufferSource()
  src.buffer = buf
  const g = ac.createGain()
  g.gain.value = CLIP_GAIN[name] * gain
  src.connect(g).connect(out(ac))
  src.start(ac.currentTime + 0.005)
  return true
}

export function soundEnabled(): boolean {
  return enabled
}

/** Master volume, 0–1 (independent of mute). */
export function soundVolume(): number {
  return volume
}

export function setSoundVolume(v: number): void {
  volume = Math.min(1, Math.max(0, v))
  if (master && ctx) master.gain.setTargetAtTime(volume, ctx.currentTime, 0.02)
  try {
    localStorage.setItem("poker.volume", String(volume))
  } catch {
    /* storage blocked: lasts for this page only */
  }
}

export function setSoundEnabled(on: boolean): void {
  enabled = on
  try {
    localStorage.setItem("poker.sound", on ? "1" : "0")
  } catch {
    /* storage blocked: lasts for this page only */
  }
}

/** A short filtered noise burst: the building block for chip clicks and card swishes. */
function burst(at: number, freq: number, q: number, dur: number, gain: number, sweepTo?: number) {
  const ac = ctx!
  const src = ac.createBufferSource()
  src.buffer = noise
  src.playbackRate.value = 0.8 + Math.random() * 0.4
  const bp = ac.createBiquadFilter()
  bp.type = "bandpass"
  bp.frequency.setValueAtTime(freq, at)
  if (sweepTo) bp.frequency.exponentialRampToValueAtTime(sweepTo, at + dur)
  bp.Q.value = q
  const g = ac.createGain()
  g.gain.setValueAtTime(0.0001, at)
  g.gain.exponentialRampToValueAtTime(gain, at + Math.min(0.006, dur / 4))
  g.gain.exponentialRampToValueAtTime(0.0001, at + dur)
  src.connect(bp).connect(g).connect(out(ac))
  src.start(at, Math.random() * 0.3, dur + 0.02)
}

/** A short pitched tone (the knock of a check, the "your turn" chime). */
function tone(at: number, freq: number, dur: number, gain: number, type: OscillatorType = "sine") {
  const ac = ctx!
  const o = ac.createOscillator()
  o.type = type
  o.frequency.setValueAtTime(freq, at)
  const g = ac.createGain()
  g.gain.setValueAtTime(0.0001, at)
  g.gain.exponentialRampToValueAtTime(gain, at + 0.008)
  g.gain.exponentialRampToValueAtTime(0.0001, at + dur)
  o.connect(g).connect(out(ac))
  o.start(at)
  o.stop(at + dur + 0.02)
}

function ready(): AudioContext | null {
  if (!enabled || volume <= 0) return null
  const ac = audio()
  return ac && ac.state === "running" ? ac : null
}

/** Chips hitting the felt / each other. More chips for bigger amounts (relative to the big blind). */
export function playChips(amount = 1, bigBlind = 2) {
  // Bet / call / raise: the recorded chip clip, a bit louder for bigger bets
  if (playClip("bet", Math.min(1.4, 0.85 + Math.log2(1 + amount / Math.max(1, bigBlind)) * 0.08))) return
  const ac = ready()
  if (!ac) return
  const bbs = amount / Math.max(1, bigBlind)
  const clicks = Math.max(2, Math.min(9, Math.round(2 + Math.log2(1 + bbs) * 1.5)))
  const t0 = ac.currentTime + 0.01
  for (let i = 0; i < clicks; i++) {
    const at = t0 + i * (0.035 + Math.random() * 0.03)
    burst(at, 3200 + Math.random() * 2200, 6, 0.045, 0.35)
    tone(at, 2400 + Math.random() * 900, 0.03, 0.03, "triangle")
  }
}

/** A pile of chips being pushed (to the pot, to the winner). */
export function playChipSweep(amount = 1, bigBlind = 2) {
  const ac = ready()
  if (!ac) return
  const t0 = ac.currentTime + 0.01
  burst(t0, 1800, 0.8, 0.22, 0.12, 900)
  const n = Math.max(4, Math.min(12, Math.round(4 + Math.log2(1 + amount / Math.max(1, bigBlind)))))
  for (let i = 0; i < n; i++) burst(t0 + 0.05 + i * 0.028 + Math.random() * 0.02, 3000 + Math.random() * 2500, 5, 0.04, 0.22)
}

/** A card sliding off the deck onto the felt. `count` cards in quick succession (the flop = 3). */
export function playDeal(count = 1) {
  const ac = ready()
  if (!ac) return
  const t0 = ac.currentTime + 0.01
  for (let i = 0; i < count; i++) {
    const at = t0 + i * 0.12
    burst(at, 2600, 1.2, 0.11, 0.3, 1200)
    burst(at + 0.09, 600, 1.5, 0.04, 0.18) // the card landing
  }
}

/** Two knuckle taps on the table. */
export function playCheck() {
  if (playClip("check")) return
  const ac = ready()
  if (!ac) return
  const t0 = ac.currentTime + 0.01
  for (const dt of [0, 0.11]) {
    tone(t0 + dt, 140, 0.09, 0.35)
    burst(t0 + dt, 900, 2, 0.04, 0.2)
  }
}

/** Cards tossed into the muck. */
export function playFold() {
  if (playClip("fold")) return
  const ac = ready()
  if (!ac) return
  burst(ac.currentTime + 0.01, 1500, 0.9, 0.2, 0.18, 500)
}

/** Going to the flop: chips gathered into the pot, then the three flop cards slide out. */
export function playGatherAndFlop() {
  if (playClip("flop")) return
  playChipSweep()
  setTimeout(() => playDeal(3), 250)
}

/** The turn or the river: one card. */
export function playTurnRiver() {
  if (playClip("card")) return
  playDeal(1)
}

/** Length of the card flicks in deal.mp3 (the file was cut right after the last flick). */
const DEAL_FLICKS_S = 0.78

/**
 * Hole cards dealt around the table, lasting exactly as long as the deal animation (`ms`):
 * a short table cuts the clip short, a full table loops the evenly spaced flicks; either way it
 * fades out as the last card lands, so the sound never runs past (or stops before) the cards.
 */
export function playHoleDeal(ms: number) {
  const ac = ready()
  const buf = clips.deal
  if (!ac || !buf) {
    playDeal(Math.max(2, Math.min(6, Math.round(ms / 250))))
    return
  }
  const dur = Math.max(0.15, ms / 1000)
  const src = ac.createBufferSource()
  src.buffer = buf
  if (dur > DEAL_FLICKS_S) {
    src.loop = true
    src.loopStart = 0
    src.loopEnd = Math.min(DEAL_FLICKS_S, buf.duration)
  }
  const g = ac.createGain()
  const t0 = ac.currentTime + 0.005
  const end = t0 + dur
  g.gain.setValueAtTime(CLIP_GAIN.deal, t0)
  g.gain.setValueAtTime(CLIP_GAIN.deal, Math.max(t0, end - 0.06))
  g.gain.linearRampToValueAtTime(0, end) // short fade, no click
  src.connect(g).connect(out(ac))
  src.start(t0)
  src.stop(end + 0.01)
}

/** Your own hole cards turning face up once they've landed. */
export function playHoleReveal() {
  playTurnRiver()
}

/** Gentle two-note chime: it's your turn. */
export function playYourTurn() {
  const ac = ready()
  if (!ac) return
  const t0 = ac.currentTime + 0.01
  tone(t0, 880, 0.25, 0.12)
  tone(t0 + 0.12, 1320, 0.35, 0.1)
}
