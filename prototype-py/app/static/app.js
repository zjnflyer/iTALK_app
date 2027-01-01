/* ==========================================================================
   即席 iTALK — Mobile-First MVP Frontend Logic (Design System v3.0)
   Single-primary-per-screen, borderless chrome, open-canvas rhythm.
   ========================================================================== */

const state = {
  tab: "home",          // home | weekly | mine
  view: "home",         // home | weekly | mine | warmup | practice | feedback
  bootstrap: null,
  lastBootstrapAt: 0,
  weekly: null,
  activeCombo: null,    // { warmup, practice }
  warmupResult: null,
  feedbackData: null,
  lastPracticeAmethystReward: null,
  lastKnownDate: "",

  // Recording runtime (Direct Web Audio -> 16kHz Mono PCM WAV, ffmpeg-free)
  stream: null,
  audioCtx: null,
  analyser: null,
  pcmNode: null,
  pcmSinkGain: null,
  pcmSampleRate: 16000,
  pcmChunks: [],
  rafId: null,
  recording: false,
  pausedForInterrupt: false,
  recStartMs: 0,
  elapsedSec: 0,
  timerId: null,
  flashTimerId: null,
  prepTimerId: null,
  prepRemaining: 0,
  cardIndex: 0,
  cardTimestampsMs: [],
  twistTriggered: false,
  twistEventMs: null,
  interruptTriggered: false,
  interruptEndMs: null,
  selectedGood: "",
  selectedFocus: "",
  reflectionSaved: false,
  micError: null,

  // User system v1 — auth/session & attempt runtime
  account: null,
  isAdmin: false,
  attemptId: null,
  attemptExpiresAt: null,
  warmupPendingSubmit: null,
  practicePendingSubmit: null,
  retryTickId: null,
};

const $shell = document.getElementById("app-shell");
const $topBar = document.getElementById("top-status-bar");
const $root = document.getElementById("screen-root");
const $nav = document.getElementById("bottom-nav");
const $overlay = document.getElementById("analyzing-overlay");
const $overlayTitle = document.getElementById("analyzing-title");
const $overlayStep = document.getElementById("analyzing-step");
const $overlayCountdown = document.getElementById("analyzing-countdown");
const $modalRoot = document.getElementById("reward-modal-root");
const $sheetRoot = document.getElementById("sheet-modal-root");
const $toast = document.getElementById("toast");

/* ==========================================================================
   UNIFIED SVG ICON SYSTEM & HUMAN-FRIENDLY MODE METADATA
   ========================================================================== */

const ICONS = {
  brandWave:
    '<path d="M5 12v0"/><path d="M9 8v8"/><path d="M13 5v14"/><path d="M17 9v6"/><path d="M21 12v0"/>',
  flame:
    '<path d="M12 2.5c2.2 2.8 5 5.4 5 9.5a5 5 0 1 1-10 0c0-2.4 1.1-4.2 2.4-5.7.2 1.7 1.1 2.7 2.2 3.1-.5-2.1-.3-4.3.4-6.9z"/>',
  flameFill:
    '<path fill="currentColor" stroke="none" d="M12.7 2.1a.6.6 0 0 0-1 .3c-.9 2.5-1.1 4.4-.7 6.1-.8-.4-1.3-1.2-1.4-2.3a.6.6 0 0 0-1-.3C6.8 7.6 5.8 9.8 5.8 12.2a6.2 6.2 0 1 0 12.4 0c0-4.2-2.6-7.1-5.5-10.1z"/>',
  shield:
    '<path d="M12 3l7 3v5c0 4.8-3 8.5-7 10-4-1.5-7-5.2-7-10V6l7-3z"/>',
  shieldFill:
    '<path fill="currentColor" stroke="none" d="M12 2.4l7.4 3.1a.8.8 0 0 1 .5.7v4.9c0 5.1-3.2 9.1-7.6 10.6a.9.9 0 0 1-.6 0C7.3 20.2 4.1 16.2 4.1 11.1V6.2a.8.8 0 0 1 .5-.7L12 2.4z"/>',
  boltFill:
    '<path fill="currentColor" stroke="none" d="M13.5 2L5 13.2h5.5L9.4 22 19 10.6h-5.6L13.5 2z"/>',
  sparklesFill:
    '<path fill="currentColor" stroke="none" d="M12 2.2l2 5.6 5.8 2-5.8 2-2 5.8-2-5.8-5.8-2 5.8-2 2-5.6zm7 13.5l1 2.5 2.5 1-2.5 1-1 2.5-1-2.5-2.5-1 2.5-1 1-2.5z"/>',
  lockFill:
    '<path fill="currentColor" stroke="none" d="M7 10V8a5 5 0 0 1 10 0v2h1a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h1zm2 0h6V8a3 3 0 0 0-6 0v2z"/>',
  trophyFill:
    '<path fill="currentColor" stroke="none" d="M7 3h10v2h3a1 1 0 0 1 1 1v2a5 5 0 0 1-4.3 4.95A5.02 5.02 0 0 1 13 15.9V18h3a1 1 0 0 1 1 1v2H7v-2a1 1 0 0 1 1-1h3v-2.1a5.02 5.02 0 0 1-3.7-2.95A5 5 0 0 1 3 8V6a1 1 0 0 1 1-1h3V3zm-2 4v1a3 3 0 0 0 2 2.83V7H5zm14 0h-2v3.83A3 3 0 0 0 19 8V7z"/>',
  trendChart:
    '<path d="M4 19h16"/><path d="M6 14.5l4.2-4.2 3.3 2.8L18.5 7"/><path d="M14.5 7h4v4"/>',
  chevronDown:
    '<path d="M6 9l6 6 6-6"/>',
  x:
    '<path d="M6 6l12 12M18 6L6 18"/>',
  sun:
    '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2.2M12 19.3v2.2M4.9 4.9l1.6 1.6M17.5 17.5l1.6 1.6M2.5 12h2.2M19.3 12h2.2M4.9 19.1l1.6-1.6M17.5 6.5l1.6-1.6"/>',
  moon:
    '<path d="M20.2 14.5A8.2 8.2 0 0 1 9.5 3.8a8.5 8.5 0 1 0 10.7 10.7z"/>',
  bolt:
    '<path d="M13 2.5L5.5 13h5.5l-1 8.5L18.5 11H13l0-8.5z"/>',
  mic:
    '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0"/><path d="M12 17.5v3.5M9 21h6"/>',
  stop:
    '<rect x="6.5" y="6.5" width="11" height="11" rx="2" fill="currentColor" stroke="none"/>',
  sparkles:
    '<path d="M12 3l1.7 4.8L18.5 9.5l-4.8 1.7L12 16l-1.7-4.8L5.5 9.5l4.8-1.7L12 3z"/><path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8L19 16z"/>',
  wind:
    '<path d="M3 9.5h11.5a2.5 2.5 0 1 0-2.5-2.5"/><path d="M3 13.5h15a2.5 2.5 0 1 1-2.5 2.5"/><path d="M3 17.5h7.5"/>',
  mouth:
    '<path d="M20 11.5a7.5 7.5 0 0 1-11.2 6.5L4 19.5l1.5-4.3A7.5 7.5 0 1 1 20 11.5z"/><path d="M9 11.5v.01"/><path d="M12 9.5v4"/><path d="M15 11.5v.01"/>',
  cube:
    '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3z"/><path d="M12 12l8-4.5M12 12v9M12 12L4 7.5"/>',
  layers:
    '<path d="M12 3l9 4.5-9 4.5-9-4.5L12 3z"/><path d="M3 12l9 4.5 9-4.5"/><path d="M3 16.5L12 21l9-4.5"/>',
  heart:
    '<path d="M12 20s-7-4.6-8.5-9A4.8 4.8 0 0 1 12 6.4 4.8 4.8 0 0 1 20.5 11c-1.5 4.4-8.5 9-8.5 9z"/>',
  messageAlert:
    '<path d="M4 6.5A2.5 2.5 0 0 1 6.5 4h11A2.5 2.5 0 0 1 20 6.5v8A2.5 2.5 0 0 1 17.5 17H9l-4.5 3.5V6.5z"/><path d="M12 8v3.5"/><circle cx="12" cy="14" r=".6" fill="currentColor"/>',
  bulb:
    '<path d="M9 18h6M10 21h4"/><path d="M8.5 14.5C7 13.3 6 11.5 6 9.5a6 6 0 1 1 12 0c0 2-1 3.8-2.5 5-.5.5-.8 1.1-.9 1.8H9.4c-.1-.7-.4-1.3-.9-1.8z"/>',
  upload:
    '<path d="M12 15V4.5"/><path d="M7.5 8.5L12 4l4.5 4.5"/><path d="M4.5 16.5v2A1.5 1.5 0 0 0 6 20h12a1.5 1.5 0 0 0 1.5-1.5v-2"/>',
  refresh:
    '<path d="M20 5v5h-5"/><path d="M19.5 10A8 8 0 1 0 20 14"/>',
  arrowLeft:
    '<path d="M19 12H5"/><path d="M11 6l-6 6 6 6"/>',
  arrowRight:
    '<path d="M5 12h14"/><path d="M13 6l6 6-6 6"/>',
  chevronRight:
    '<path d="M9 6l6 6-6 6"/>',
  check:
    '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  volume:
    '<path d="M11 5L6 9H3v6h3l5 4V5z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/><path d="M18.5 6a8.5 8.5 0 0 1 0 12"/>',
  target:
    '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4.5"/><circle cx="12" cy="12" r="1.2" fill="currentColor" stroke="none"/>',
  alertTriangle:
    '<path d="M12 3.5L21 19H3L12 3.5z"/><path d="M12 9.5v4.5"/><circle cx="12" cy="16.5" r=".7" fill="currentColor" stroke="none"/>',
  pen:
    '<path d="M4 20l4.2-1 9.6-9.6a2 2 0 0 0-2.8-2.8L5.4 16.2 4 20z"/><path d="M13.5 8l2.5 2.5"/>',
  activity:
    '<path d="M3 12h4l2.5-6 4.5 12 2.5-6H21"/>',
  transcript:
    '<path d="M5 6h14M5 12h10M5 18h12"/>',
  clock:
    '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5v4.5l3 1.8"/>',
  eyeOff:
    '<path d="M3 3l18 18"/><path d="M10.6 10.6a2 2 0 0 0 2.8 2.8"/><path d="M9.4 5.2A9.8 9.8 0 0 1 12 5c5.2 0 9 4.5 9.8 7-.3 1-1.1 2.4-2.3 3.7"/><path d="M6.2 6.2C4.2 7.7 2.8 9.8 2.2 12c.9 2.5 4.6 7 9.8 7 1.7 0 3.3-.4 4.7-1.1"/>',
  logout:
    '<path d="M10 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h4"/><path d="M14 8l4 4-4 4"/><path d="M18 12H9"/>',
};

function icon(name, size = 18, cls = "") {
  const path = ICONS[name] || ICONS.sparkles;
  const c = cls ? ` class="${cls}"` : "";
  return `<svg${c} viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="2.15" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${path}</svg>`;
}

/* ==========================================================================
   DUOLINGO-INSPIRED CEL-SHADED CARTOON SVG ICONS (ORIGINAL ARTWORK)
   Self-contained multi-facet flat-vector layers (zero SVG ID collisions).
   ========================================================================== */

function cartoonAmethyst(size = 24, showcase = false) {
  const shadow = showcase
    ? '<ellipse cx="32" cy="58.5" rx="18" ry="4.2" fill="#141413" opacity="0.16"/>'
    : "";
  const sideCrystal = showcase
    ? `
      <path d="M12.5 39.5 L19.2 28.5 L24.5 36.5 L21.8 50.2 L14.8 48.2 Z" fill="#7D4DC4"/>
      <path d="M12.5 39.5 L19.2 28.5 L20.8 39.5 L14.8 48.2 Z" fill="#B990F7"/>
      <path d="M15.4 39.2 L18.7 32.8 L19.2 38.8 Z" fill="#E3CEFF" opacity="0.85"/>
    `
    : "";
  const sparkles = showcase
    ? `
      <path d="M52.5 11.5 L53.9 15.1 L57.5 16.5 L53.9 17.9 L52.5 21.5 L51.1 17.9 L47.5 16.5 L51.1 15.1 Z" fill="#E7D1FF"/>
      <path d="M10.5 17.5 L11.5 20 L14 21 L11.5 22 L10.5 24.5 L9.5 22 L7 21 L9.5 20 Z" fill="#C9A2FA"/>
      <circle cx="53.5" cy="41.5" r="2" fill="#D9BDFF" opacity="0.85"/>
    `
    : "";

  return `
    <svg class="cartoon-svg" viewBox="0 0 64 64" width="${size}" height="${size}" aria-hidden="true">
      ${shadow}
      ${sideCrystal}
      <!-- Outer plump hexagonal amethyst base -->
      <path d="M30.2 6.8 Q32 5.4 33.8 6.8 L48.6 18.8 Q50.4 20.3 50.1 22.7 L47.8 41.2 Q47.5 43.5 45.7 45 L33.8 54.4 Q32 55.8 30.2 54.4 L18.3 45 Q16.5 43.5 16.2 41.2 L13.9 22.7 Q13.6 20.3 15.4 18.8 Z" fill="#6334A8"/>
      <!-- Upper-left luminous crown facet -->
      <path d="M32 7.5 L16 20.5 L24.2 24.2 L32 16.8 Z" fill="#E2C8FF"/>
      <!-- Upper-right crown facet -->
      <path d="M32 7.5 L48 20.5 L39.8 24.2 L32 16.8 Z" fill="#B78BF5"/>
      <!-- Left middle bevel -->
      <path d="M16 20.5 L24.2 24.2 L24.5 40.2 L17.8 42.4 Z" fill="#A370EC"/>
      <!-- Center front table facet -->
      <path d="M32 16.8 L39.8 24.2 L39.5 40.2 L32 46.2 L24.5 40.2 L24.2 24.2 Z" fill="#8E58DF"/>
      <!-- Subtle upper inner sheen on table facet -->
      <path d="M32 16.8 L39.8 24.2 L24.2 24.2 Z" fill="#AD7DF2" opacity="0.72"/>
      <!-- Right middle bevel -->
      <path d="M48 20.5 L46.2 42.4 L39.5 40.2 L39.8 24.2 Z" fill="#7543C2"/>
      <!-- Lower-left bevel -->
      <path d="M17.8 42.4 L24.5 40.2 L32 46.2 L32 53.6 Z" fill="#7B48C9"/>
      <!-- Lower-right deep shadow bevel -->
      <path d="M46.2 42.4 L32 53.6 L32 46.2 L39.5 40.2 Z" fill="#552A96"/>
      <!-- Crisp cel-shaded specular glint -->
      <path d="M22.2 20.8 L28.4 15.6" stroke="#FFFFFF" stroke-width="3.2" stroke-linecap="round" opacity="0.88"/>
      <circle cx="26.5" cy="27.2" r="2.2" fill="#FFFFFF" opacity="0.72"/>
      ${sparkles}
    </svg>
  `;
}

function cartoonShield(size = 24, showcase = false) {
  const shadow = showcase
    ? '<ellipse cx="32" cy="59" rx="18.5" ry="4.2" fill="#141413" opacity="0.16"/>'
    : "";
  const sparkles = showcase
    ? `
      <path d="M53.5 9.5 L54.8 12.7 L58 14 L54.8 15.3 L53.5 18.5 L52.2 15.3 L49 14 L52.2 12.7 Z" fill="#9EE2FF"/>
      <path d="M10.5 25 L11.5 27.6 L14.1 28.6 L11.5 29.6 L10.5 32.2 L9.5 29.6 L6.9 28.6 L9.5 27.6 Z" fill="#FFE082"/>
    `
    : "";

  return `
    <svg class="cartoon-svg" viewBox="0 0 64 64" width="${size}" height="${size}" aria-hidden="true">
      ${shadow}
      <!-- Outer 3D shield rim base (deep cerulean) -->
      <path d="M32 6.5 C39 10.6 46 12.4 51.5 13.4 C53.2 13.7 54.4 15.2 54.4 17 V31.2 C54.4 43.2 44.8 52.1 33.4 56.2 Q32 56.7 30.6 56.2 C19.2 52.1 9.6 43.2 9.6 31.2 V17 C9.6 15.2 10.8 13.7 12.5 13.4 C18 12.4 25 10.6 32 6.5 Z" fill="#215EA3"/>
      <!-- Bright sky-blue upper/main sculpted rim -->
      <path d="M32 6.5 C39 10.6 46 12.4 51.5 13.4 C53.2 13.7 54.4 15.2 54.4 17 V30 C54.4 41.4 45.2 50 33.4 54.2 Q32 54.7 30.6 54.2 C18.8 50 9.6 41.4 9.6 30 V17 C9.6 15.2 10.8 13.7 12.5 13.4 C18 12.4 25 10.6 32 6.5 Z" fill="#3D97DF"/>
      <!-- Upper-left luminous frost rim bevel -->
      <path d="M32 6.5 C25 10.6 18 12.4 12.5 13.4 C10.8 13.7 9.6 15.2 9.6 17 V30 C9.6 34.4 10.9 38.4 13.1 41.8 L16.2 38.6 C14.9 35.8 14.2 32.8 14.2 29.6 V18.5 C19.5 17.5 25.7 15.8 32 12 Z" fill="#77CEF8"/>
      <!-- Inner recessed crest plate (left lighter half + right darker half) -->
      <path d="M32 12.6 C26.2 16 20.4 17.6 15.4 18.5 V30 C15.4 39.2 22.8 46.2 32 49.6 Z" fill="#2D78C6"/>
      <path d="M32 12.6 C37.8 16 43.6 17.6 48.6 18.5 V30 C48.6 39.2 41.2 46.2 32 49.6 Z" fill="#2260A8"/>
      <!-- Soft inner emblem halo -->
      <circle cx="32" cy="31.5" r="11.5" fill="#4CA9ED" opacity="0.34"/>
      <!-- Sheltered speaking-spark emblem (warm gold + bright ivory core) -->
      <path d="M32 19.6 C36.2 24.4 40.4 28.6 40.4 33.8 A8.4 8.4 0 1 1 23.6 33.8 C23.6 28.6 27.8 24.4 32 19.6 Z" fill="#FFB845"/>
      <path d="M32 19.6 C27.8 24.4 23.6 28.6 23.6 33.8 A8.4 8.4 0 0 0 32 42.2 Z" fill="#FFD36B"/>
      <path d="M32 27.6 C34.5 30.2 36.4 32.3 36.4 35.2 A4.4 4.4 0 1 1 27.6 35.2 C27.6 32.3 29.5 30.2 32 27.6 Z" fill="#FFFDF7"/>
      <!-- Glossy upper-left rim glint -->
      <path d="M15.8 16.5 C19.6 15.6 23.6 14.3 27.2 12.3" stroke="#FFFFFF" stroke-width="2.6" stroke-linecap="round" opacity="0.82"/>
      ${sparkles}
    </svg>
  `;
}

function cartoonEnergy(size = 24, { showcase = false, level = 5, max = 5 } = {}) {
  const isEmpty = Number(level) <= 0;
  const isPartial = !isEmpty && Number(level) < Number(max || 5);
  const bodyColor = isEmpty ? "#958E85" : isPartial ? "#E48839" : "#EB6857";
  const sheenColor = isEmpty ? "#B3ACA3" : isPartial ? "#FFBE78" : "#FFA394";
  const depthColor = isEmpty ? "#6B645D" : isPartial ? "#B2611D" : "#BC4233";
  const nubColor = isEmpty ? "#A69F96" : isPartial ? "#F2A25A" : "#F38574";
  const boltColor = isEmpty ? "#E8E2D9" : "#FFFBF4";
  const boltShadow = isEmpty ? "#7D766E" : isPartial ? "#C97024" : "#CC4939";

  const shadow = showcase
    ? '<ellipse cx="30.5" cy="54.5" rx="20.5" ry="4.2" fill="#141413" opacity="0.16"/>'
    : "";
  const sparkles = showcase && !isEmpty
    ? `
      <path d="M51 9.5 L52.2 12.5 L55.2 13.7 L52.2 14.9 L51 17.9 L49.8 14.9 L46.8 13.7 L49.8 12.5 Z" fill="#FFD178"/>
      <circle cx="11.5" cy="12" r="2.2" fill="#FFA898"/>
      <circle cx="55.5" cy="44" r="1.8" fill="#FFB878"/>
    `
    : "";

  return `
    <svg class="cartoon-svg" viewBox="0 0 64 64" width="${size}" height="${size}" aria-hidden="true">
      ${shadow}
      <!-- Right battery terminal nub with 3D underside -->
      <rect x="51" y="25.5" width="8.5" height="15" rx="4.2" fill="${depthColor}"/>
      <rect x="51" y="23.5" width="8.5" height="14.5" rx="4.2" fill="${nubColor}"/>
      <!-- Chunky battery 3D bottom lip -->
      <rect x="5.5" y="17.5" width="48.5" height="33.5" rx="11" fill="${depthColor}"/>
      <!-- Main rounded battery body -->
      <rect x="5.5" y="13.5" width="48.5" height="33" rx="11" fill="${bodyColor}"/>
      <!-- Top cel-shaded glossy sheen band -->
      <rect x="10.5" y="16.8" width="38.5" height="7.5" rx="3.75" fill="${sheenColor}" opacity="0.72"/>
      <!-- Crisp upper-left glass highlight -->
      <rect x="11.5" y="18.2" width="11" height="3.4" rx="1.7" fill="#FFFFFF" opacity="0.82"/>
      <!-- Lightning bolt drop shadow for crisp depth -->
      <path d="M32.4 20.6 L21.4 33.4 H28.8 L26.5 43.2 L38.6 29.8 H31.1 Z" fill="${boltShadow}" stroke="${boltShadow}" stroke-width="2" stroke-linejoin="round" opacity="0.55"/>
      <!-- Chunky rounded lightning bolt -->
      <path d="M32.2 19 L21.2 31.8 H28.6 L26.3 41.6 L38.4 28.2 H30.9 Z" fill="${boltColor}" stroke="${boltColor}" stroke-width="1.8" stroke-linejoin="round"/>
      ${sparkles}
    </svg>
  `;
}

function cartoonAbility(size = 24, showcase = false) {
  const shadow = showcase
    ? '<ellipse cx="32" cy="57.5" rx="19" ry="4.2" fill="#141413" opacity="0.16"/>'
    : "";
  const sparkles = showcase
    ? `
      <path d="M53.5 9.5 L54.8 12.6 L57.9 13.9 L54.8 15.2 L53.5 18.3 L52.2 15.2 L49.1 13.9 L52.2 12.6 Z" fill="#FFE285"/>
    `
    : "";

  return `
    <svg class="cartoon-svg" viewBox="0 0 64 64" width="${size}" height="${size}" aria-hidden="true">
      ${shadow}
      <!-- 3D bottom lip of emerald speaking badge -->
      <rect x="7" y="13.5" width="50" height="41" rx="14" fill="#23704B"/>
      <!-- Main chunky emerald-sage squircle body -->
      <rect x="7" y="9" width="50" height="40.5" rx="14" fill="#3BA370"/>
      <!-- Upper mint-emerald sheen strip -->
      <rect x="12" y="12.2" width="40" height="8" rx="4" fill="#6FD4A1" opacity="0.65"/>
      <!-- Subtle recessed inner medallion -->
      <rect x="13" y="16.5" width="38" height="27.5" rx="9.5" fill="#2D8A5D" opacity="0.52"/>
      <!-- Top-left specular highlight -->
      <rect x="13.5" y="13.5" width="10.5" height="3.2" rx="1.6" fill="#FFFFFF" opacity="0.82"/>
      <!-- Impromptu voice-wave crown glyph (5 chunky ivory acoustic bars) -->
      <rect x="17.5" y="28.5" width="4.4" height="9.5" rx="2.2" fill="#FAF8F4" opacity="0.9"/>
      <rect x="23.7" y="24" width="4.4" height="16" rx="2.2" fill="#FAF8F4"/>
      <rect x="29.8" y="19.5" width="4.4" height="22.5" rx="2.2" fill="#FFFFFF"/>
      <rect x="35.9" y="24" width="4.4" height="16" rx="2.2" fill="#FAF8F4"/>
      <rect x="42.1" y="28.5" width="4.4" height="9.5" rx="2.2" fill="#FAF8F4" opacity="0.9"/>
      <!-- Golden mastery spark crowning the center wave -->
      <path d="M32 13 L33.1 15.5 L35.6 16.6 L33.1 17.7 L32 20.2 L30.9 17.7 L28.4 16.6 L30.9 15.5 Z" fill="#FFE380"/>
      ${sparkles}
    </svg>
  `;
}

function cartoonFlame(size = 22, { active = false } = {}) {
  const outer = active ? "#EA7C1F" : "#9E978E";
  const depth = active ? "#C75A0D" : "#7F7870";
  const inner = active ? "#FFD04B" : "#C5BEB5";
  const core = active ? "#FFF6CC" : "#DCD6CE";
  return `
    <svg class="cartoon-svg" viewBox="0 0 64 64" width="${size}" height="${size}" aria-hidden="true">
      <path d="M34.5 7.5 C42.8 16.2 49.5 24.4 49.5 36.2 A17.5 17.5 0 1 1 14.5 36.2 C14.5 29.2 17.4 23.1 21.8 18.8 C22.1 23.3 24.3 25.8 27.1 26.8 C25.8 20.6 28.4 13.6 34.5 7.5 Z" fill="${depth}"/>
      <path d="M34.2 7.8 C42.1 16 48.2 23.8 48.2 35 A16.4 16.4 0 1 1 15.4 35 C15.4 28.6 18 22.8 22 18.8 C22.4 23.1 24.5 25.5 27.2 26.4 C26 20.4 28.5 13.7 34.2 7.8 Z" fill="${outer}"/>
      <path d="M33.2 25.5 C37.8 30.2 40.8 34.2 40.8 39.8 A8.8 8.8 0 1 1 23.2 39.8 C23.2 35.8 25.2 32.5 27.8 30.2 C28.1 32.5 29.4 33.7 30.8 34.2 C30.3 31.2 31.1 28.2 33.2 25.5 Z" fill="${inner}"/>
      <circle cx="31.5" cy="42.5" r="3.6" fill="${core}" opacity="0.9"/>
    </svg>
  `;
}

function toLocalDateIso(dt = new Date()) {
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
}

const MODE_META_UI = {
  M01: { name: "指物乱叫", shortName: "指物乱叫", icon: "bolt" },
  M24: { name: "落地收尾", shortName: "落地收尾", icon: "wind" },
  M02: { name: "绕口令聚焦", shortName: "绕口令", icon: "mouth" },
  M06: { name: "随机词盲盒", shortName: "随机词盲盒", category: "随机词", icon: "cube" },
  M07: { name: "结构框架快答", shortName: "结构框架", category: "结构框架", icon: "layers" },
  M09: { name: "先热爱后姓名", shortName: "先热爱后姓名", category: "先热爱", icon: "heart" },
  M10: { name: "突发词融入", shortName: "突发词融入", category: "突发词", icon: "bolt" },
  M19: { name: "打断控场对练", shortName: "打断控场", category: "打断控场", icon: "messageAlert" },
};

const MEDAL_ICON_MAP = {
  sparkles: "sparklesFill",
  shield: "shieldFill",
  flame: "flameFill",
  bolt: "boltFill",
  trophy: "trophyFill",
};

const TIER_LABELS = {
  1: "入门",
  2: "进阶",
  3: "精通",
  4: "传奇",
};

const ACHIEVEMENT_BADGE_VERSION = "3.7";

const TIER_TONE_MAP = {
  1: "sage",
  2: "slate",
  3: "ochre",
  4: "amethyst",
};

function medalIconName(name) {
  return MEDAL_ICON_MAP[name] || name || "sparklesFill";
}

function renderAchievementBadge(a, { size = 68, compact = false, forceUnlocked = false } = {}) {
  const key = a && a.key ? String(a.key) : "first_loop";
  const unlocked = forceUnlocked || Boolean(a && a.unlocked);
  const tier = Number((a && a.tier) || 1);
  const tone = TIER_TONE_MAP[tier] || (a && a.tone) || "sage";
  const tag = a && a.badge_tag ? String(a.badge_tag) : "";
  const src = (a && a.icon_url) || `/static/assets/achievements/${encodeURIComponent(key)}.svg`;
  const cls = [
    "ach-badge",
    unlocked ? "is-unlocked" : "is-locked",
    `is-tone-${escapeHtml(tone)}`,
    a && Number(a.tier) === 4 ? "is-legendary" : "",
    compact ? "is-compact" : "",
  ]
    .filter(Boolean)
    .join(" ");

  const tagHtml = tag
    ? `<span class="ach-badge-tag tabular" aria-hidden="true">${escapeHtml(tag)}</span>`
    : "";

  const lockedDotHtml = !unlocked
    ? `<span class="ach-badge-lock-corner" aria-hidden="true">${icon("lockFill", compact ? 9 : 10)}</span>`
    : "";

  return `
    <span class="${cls}" style="width:${size}px;height:${size}px;">
      <img
        class="ach-badge-img"
        src="${escapeHtml(src)}?v=${ACHIEVEMENT_BADGE_VERSION}"
        alt="${escapeHtml((a && a.title) || "成就徽章")}"
        width="${size}"
        height="${size}"
        loading="lazy"
        decoding="async"
        draggable="false"
      />
      ${tagHtml}
      ${lockedDotHtml}
    </span>
  `;
}

function modeUi(code, fallbackName = "即兴练习") {
  return MODE_META_UI[code] || { name: fallbackName, shortName: fallbackName, icon: "sparkles" };
}

function cleanTipText(tip) {
  return String(tip || "")
    .replace(/[（(][^）)]*\bM\d{2}\b[^）)]*[）)]/g, "")
    .replace(/\s*·\s*M\d{2}\b/g, "")
    .trim();
}

function getAppearancePref() {
  try {
    const params = new URLSearchParams(window.location.search);
    const urlTheme = params.get("theme");
    if (urlTheme === "light" || urlTheme === "dark") return urlTheme;
    const saved = localStorage.getItem("morning_mist_theme");
    if (saved === "light" || saved === "dark") return saved;
  } catch {}
  return "system";
}

function setAppearancePref(pref) {
  const norm = pref === "light" || pref === "dark" ? pref : "system";
  try {
    const url = new URL(window.location.href);
    url.searchParams.delete("theme");
    window.history.replaceState({}, "", url.pathname + url.search + url.hash);
    if (norm === "system") {
      localStorage.removeItem("morning_mist_theme");
    } else {
      localStorage.setItem("morning_mist_theme", norm);
    }
  } catch {}
  applyHostTheme();
  emitAppEvent("theme:changed", { pref: norm, theme: document.documentElement.dataset.theme });
}

function resolveHostTheme() {
  const pref = getAppearancePref();
  if (pref === "light" || pref === "dark") return pref;
  return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches
    ? "dark"
    : "light";
}

function applyHostTheme() {
  document.documentElement.dataset.theme = resolveHostTheme();
}

function syncThemeFromHost() {
  applyHostTheme();
  window.addEventListener("storage", (e) => {
    if (e.key === "morning_mist_theme") {
      applyHostTheme();
      if (state.view === "mine") renderMine();
    }
  });
  if (window.matchMedia) {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => {
      applyHostTheme();
      if (state.view === "mine") renderMine();
    };
    if (mq.addEventListener) mq.addEventListener("change", onChange);
    else if (mq.addListener) mq.addListener(onChange);
  }
}

function isTipHidden() {
  try {
    return localStorage.getItem("italk_hide_tip") === "1";
  } catch {
    return false;
  }
}

function setTipHidden(hidden) {
  try {
    localStorage.setItem("italk_hide_tip", hidden ? "1" : "0");
  } catch {}
}

function showToast(msg, ms = 2600) {
  $toast.textContent = msg;
  $toast.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => $toast.classList.add("hidden"), ms);
}

function hideToast() {
  clearTimeout(showToast._t);
  if ($toast) $toast.classList.add("hidden");
}

function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatMMSS(sec) {
  const s = Math.max(0, Math.floor(sec));
  const mm = String(Math.floor(s / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

function highlightFillers(text) {
  const escaped = escapeHtml(text);
  return escaped.replace(
    /(那个|然后|就是说?|其实|怎么说呢?|嗯+|呃+|\bum+\b|\buh+\b|\ber+\b|\blike\b|\byou\s+know\b|\bi\s+mean\b|\bkind\s+of\b|\bsort\s+of\b|\bactually\b|\bbasically\b)/gi,
    '<span class="filler-hl">$1</span>'
  );
}

const _appListeners = new Set();

function emitAppEvent(name, detail = {}) {
  _appListeners.forEach((fn) => {
    try {
      fn(name, detail);
    } catch {}
  });
}

function getScopedHeaders(extra = {}) {
  const headers = { ...extra };
  if (window.__iTALK_USER_ID__) {
    headers["X-iTALK-User-Id"] = window.__iTALK_USER_ID__;
  }
  // Local Test Workbench only: lets its direct audio injection keep working
  // without a practice attempt.  The server ignores this header unless
  // ITALK_ALLOW_TEST_MODE=1 (never in production).
  if (window.__iTALK_TEST_MODE_ACTIVE__) {
    headers["X-iTALK-Test-Bypass"] = "1";
  }
  return headers;
}

(function initSandboxHeaderFromUrl() {
  try {
    const p = new URLSearchParams(window.location.search);
    const flag = (p.get("test") || p.get("mode") || "").toLowerCase();
    if (flag === "1" || flag === "true" || flag === "test") {
      const target = sessionStorage.getItem("italk_test_target") || "sandbox";
      window.__iTALK_USER_ID__ = target === "production" ? null : "test-sandbox-user";
    }
  } catch {}
})();

function isAuthEndpoint(url) {
  return String(url || "").startsWith("/api/auth/");
}

/** Parse FastAPI {detail, code} errors and keep Retry-After for countdowns/retries. */
async function buildApiError(res) {
  let raw = "";
  try {
    raw = await res.text();
  } catch {}
  let payload = null;
  if (raw) {
    try {
      payload = JSON.parse(raw);
    } catch {
      payload = null;
    }
  }
  let detail = `HTTP ${res.status}`;
  let code = null;
  if (payload && payload.detail !== undefined) {
    detail = typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail);
  } else if (raw) {
    detail = raw.slice(0, 400);
  }
  if (payload && payload.code) code = String(payload.code);
  const err = new Error(detail);
  err.status = res.status;
  err.code = code;
  const retryAfter = res.headers.get("Retry-After");
  if (retryAfter) {
    const n = Number(retryAfter);
    err.retryAfter = Number.isFinite(n) ? n : retryAfter;
  }
  return err;
}

/** Drop all in-app user state/UI when the session is gone (gate takes over). */
function resetAppForAuthGate() {
  abortActiveTimers();
  try {
    closePurchaseSheet();
  } catch {}
  try {
    closeRewardModal();
  } catch {}
  try {
    setAnalyzing(false);
  } catch {}
  clearRetryCountdown();
  state.tab = "home";
  state.view = "home";
  _bootstrapSeq += 1;
  _bootstrapPromise = null;
  state.bootstrap = null;
  state.lastBootstrapAt = 0;
  state.weekly = null;
  state.activeCombo = null;
  state.warmupResult = null;
  state.feedbackData = null;
  state.account = null;
  state.isAdmin = false;
  state.attemptId = null;
  state.attemptExpiresAt = null;
  state.warmupPendingSubmit = null;
  state.practicePendingSubmit = null;
  state.lastAcousticsJson = null;
  state.recording = false;
  state.pausedForInterrupt = false;
  state.elapsedSec = 0;
  state.micError = null;
  if ($root) $root.innerHTML = "";
  if ($nav) $nav.classList.add("hidden");
  if ($topBar) $topBar.innerHTML = "";
  if ($shell) $shell.dataset.view = "home";
  if ($overlay) $overlay.classList.add("hidden");
  const wb = document.getElementById("test-workbench");
  if (wb) wb.classList.add("hidden");
  const fab = document.getElementById("test-drawer-fab");
  if (fab) fab.classList.add("hidden");
}

async function expireAuthSession(err) {
  resetAppForAuthGate();
  try {
    if (window.__iTALK_AUTH__ && typeof window.__iTALK_AUTH__.handleUnauthorized === "function") {
      await window.__iTALK_AUTH__.handleUnauthorized();
    }
  } catch {}
  if (err) err.isAuthExpired = true;
}

async function apiGet(url) {
  const res = await fetch(url, { headers: getScopedHeaders() });
  if (!res.ok) {
    const err = await buildApiError(res);
    if (res.status === 401 && !isAuthEndpoint(url)) await expireAuthSession(err);
    throw err;
  }
  return res.json();
}

async function apiPostJson(url, data) {
  const res = await fetch(url, {
    method: "POST",
    headers: getScopedHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(data),
  });
  if (!res.ok) {
    const err = await buildApiError(res);
    if (res.status === 401 && !isAuthEndpoint(url)) await expireAuthSession(err);
    throw err;
  }
  return res.json();
}

async function apiPostForm(url, formData) {
  const res = await fetch(url, {
    method: "POST",
    headers: getScopedHeaders(),
    body: formData,
  });
  if (!res.ok) {
    const err = await buildApiError(res);
    if (res.status === 401 && !isAuthEndpoint(url)) await expireAuthSession(err);
    throw err;
  }
  return res.json();
}

/* ==========================================================================
   AUDIO RECORDING & LIVE WAVEFORM ENGINE (Direct 16kHz PCM WAV, ffmpeg-free)
   ========================================================================== */

const TARGET_WAV_SR = 16000;

function mergeFloat32Chunks(chunks) {
  let totalLen = 0;
  for (let i = 0; i < chunks.length; i++) totalLen += chunks[i].length;
  const merged = new Float32Array(totalLen);
  let offset = 0;
  for (let i = 0; i < chunks.length; i++) {
    merged.set(chunks[i], offset);
    offset += chunks[i].length;
  }
  return merged;
}

function downsampleLinear(samples, srcRate, dstRate) {
  if (srcRate === dstRate || samples.length === 0) return samples;
  const ratio = srcRate / dstRate;
  const dstLen = Math.max(1, Math.round(samples.length / ratio));
  const out = new Float32Array(dstLen);
  for (let i = 0; i < dstLen; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.min(samples.length, Math.max(start + 1, Math.floor((i + 1) * ratio)));
    let sum = 0;
    for (let j = start; j < end; j++) sum += samples[j];
    out[i] = sum / (end - start);
  }
  return out;
}

async function resampleToTargetRate(samples, srcRate, dstRate = TARGET_WAV_SR) {
  if (srcRate === dstRate || samples.length === 0) return samples;
  const OfflineCtx = window.OfflineAudioContext || window.webkitOfflineAudioContext;
  if (OfflineCtx) {
    try {
      const dstLen = Math.max(1, Math.ceil((samples.length * dstRate) / srcRate));
      const offline = new OfflineCtx(1, dstLen, dstRate);
      const buf = offline.createBuffer(1, samples.length, srcRate);
      buf.copyToChannel(samples, 0);
      const src = offline.createBufferSource();
      src.buffer = buf;
      src.connect(offline.destination);
      src.start(0);
      const rendered = await offline.startRendering();
      return rendered.getChannelData(0);
    } catch {
      // Fallback cleanly to deterministic box-average downsampler
    }
  }
  return downsampleLinear(samples, srcRate, dstRate);
}

function percentileSorted(sorted, pct) {
  const n = sorted.length;
  if (n === 0) return 0;
  if (n === 1) return sorted[0];
  const pos = (pct / 100) * (n - 1);
  const lo = Math.floor(pos);
  const hi = Math.min(n - 1, lo + 1);
  const frac = pos - lo;
  return sorted[lo] * (1 - frac) + sorted[hi] * frac;
}

function analyzePcmAcoustics(samples, sampleRate = TARGET_WAV_SR) {
  const n = samples.length;
  const durationMs = Math.round((n / Math.max(sampleRate, 1)) * 1000);
  if (durationMs < 200 || n < sampleRate * 0.2) {
    return {
      duration_ms: durationMs,
      effective_speech_ms: 0,
      first_speech_latency_ms: durationMs,
      speech_segments: [],
      silence_segments: [[0, durationMs]],
      pause_gaps: [[0, durationMs]],
      valid_pause_count: 0,
      valid_pause_ratio: 0,
      f0_median_hz: 0,
      f0_iqr_hz: 0,
      f0_first_15s_ratio: 1,
      pitch_variation_level: "unknown",
      rms_cv: 0,
    };
  }
  const frameLen = Math.max(2, Math.floor((sampleRate * 20) / 1000));
  const hopLen = Math.max(1, Math.floor((sampleRate * 10) / 1000));
  const nFrames = Math.max(1, 1 + Math.floor((n - frameLen) / hopLen));

  const sqPrefix = new Float64Array(n + 1);
  const zcPrefix = new Int32Array(n + 1);
  let sqAcc = 0;
  let zcAcc = 0;
  let prev = samples[0];
  sqAcc += prev * prev;
  sqPrefix[1] = sqAcc;
  for (let i = 1; i < n; i++) {
    const cur = samples[i];
    sqAcc += cur * cur;
    sqPrefix[i + 1] = sqAcc;
    if ((prev < 0 && cur > 0) || (prev > 0 && cur < 0)) zcAcc += 1;
    zcPrefix[i + 1] = zcAcc;
    prev = cur;
  }

  const invFrame = 1 / frameLen;
  const invZc = 1 / Math.max(1, frameLen - 1);
  const rms = new Float32Array(nFrames);
  const zcr = new Float32Array(nFrames);
  for (let i = 0; i < nFrames; i++) {
    const s0 = i * hopLen;
    const s1 = s0 + frameLen;
    rms[i] = Math.sqrt((sqPrefix[s1] - sqPrefix[s0]) * invFrame + 1e-12);
    zcr[i] = (zcPrefix[s1] - zcPrefix[s0]) * invZc;
  }

  const rmsSorted = Array.from(rms).sort((a, b) => a - b);
  const noiseFloor = percentileSorted(rmsSorted, 15);
  const peakRms = percentileSorted(rmsSorted, 95);
  let thresh = Math.max(0.012, noiseFloor * 2.4, peakRms * 0.14);
  if (peakRms < 0.02) thresh = Math.max(0.004, peakRms * 0.35);

  const smoothed = new Uint8Array(nFrames);
  for (let i = 0; i < nFrames; i++) smoothed[i] = rms[i] > thresh ? 1 : 0;

  let i = 0;
  while (i < nFrames) {
    if (!smoothed[i]) {
      let j = i;
      while (j < nFrames && !smoothed[j]) j++;
      if (i > 0 && j < nFrames && j - i <= 14) {
        for (let k = i; k < j; k++) smoothed[k] = 1;
      }
      i = j;
    } else {
      i++;
    }
  }

  const speechSegments = [];
  const silenceSegments = [];
  const pauseGaps = [];
  let idx = 0;
  while (idx < nFrames) {
    const st = smoothed[idx];
    let end = idx;
    while (end < nFrames && smoothed[end] === st) end++;
    const startMs = idx * 10;
    const endMs = Math.min(durationMs, end * 10 + 20);
    if (st) {
      if (endMs - startMs >= 100) speechSegments.push([startMs, endMs]);
    } else {
      const gapMs = endMs - startMs;
      if (gapMs >= 180) pauseGaps.push([startMs, endMs]);
      if (gapMs >= 300) silenceSegments.push([startMs, endMs]);
    }
    idx = end;
  }

  const effectiveSpeechMs = speechSegments.reduce((acc, s) => acc + (s[1] - s[0]), 0);
  const firstSpeechLatencyMs = speechSegments.length ? speechSegments[0][0] : durationMs;
  const firstStart = speechSegments.length ? speechSegments[0][0] : 0;
  const lastEnd = speechSegments.length ? speechSegments[speechSegments.length - 1][1] : durationMs;
  const validPauses = speechSegments.length
    ? silenceSegments.filter(([s, e]) => s >= firstStart && e <= lastEnd && e - s >= 450 && e - s <= 1800)
    : [];
  const validPauseMs = validPauses.reduce((acc, s) => acc + (s[1] - s[0]), 0);
  const validPauseRatio = Math.round((validPauseMs / Math.max(durationMs, 1)) * 1000) / 1000;

  // Fast YIN CMNDF F0 estimator (decimated to ~8kHz, up to 160 voiced frames)
  const decim = sampleRate >= 16000 ? 2 : 1;
  const srEff = sampleRate / decim;
  const minLag = Math.max(2, Math.floor(srEff / 400));
  const maxLag = Math.floor(srEff / 75);
  const winW = maxLag;
  const rawNeed = (winW + maxLag + 1) * decim;
  let voicedCandidates = [];
  for (let fi = 0; fi < nFrames; fi += 2) {
    if (smoothed[fi] && zcr[fi] <= 0.35 && fi * hopLen + rawNeed < n) voicedCandidates.push(fi);
  }
  if (voicedCandidates.length > 160) {
    const step = voicedCandidates.length / 160;
    voicedCandidates = Array.from({ length: 160 }, (_, k) => voicedCandidates[Math.floor(k * step)]);
  }
  const f0Values = [];
  const diff = new Float32Array(maxLag + 1);
  const cmndf = new Float32Array(maxLag + 1);
  for (let c = 0; c < voicedCandidates.length; c++) {
    const fi = voicedCandidates[c];
    const start = fi * hopLen;
    let energyBase = 0;
    for (let k = 0; k < winW; k++) {
      const v = samples[start + k * decim];
      energyBase += v * v;
    }
    if (energyBase < 1e-6) continue;
    let eShift = energyBase;
    for (let tau = 1; tau <= maxLag; tau++) {
      const oldV = samples[start + (tau - 1) * decim];
      const newV = samples[start + (tau + winW - 1) * decim];
      eShift += newV * newV - oldV * oldV;
      let cross = 0;
      for (let k = 0; k < winW; k++) {
        cross += samples[start + k * decim] * samples[start + (k + tau) * decim];
      }
      const d = energyBase + eShift - 2 * cross;
      diff[tau] = d > 0 ? d : 0;
    }
    cmndf[0] = 1;
    let runSum = 0;
    for (let tau = 1; tau <= maxLag; tau++) {
      runSum += diff[tau];
      cmndf[tau] = runSum > 1e-9 ? (diff[tau] * tau) / runSum : 1;
    }
    let chosen = 0;
    for (let tau = minLag; tau < maxLag; tau++) {
      if (cmndf[tau] < 0.2 && cmndf[tau] <= cmndf[tau + 1]) {
        while (tau + 1 < maxLag && cmndf[tau + 1] < cmndf[tau]) tau++;
        chosen = tau;
        break;
      }
    }
    if (!chosen) {
      let bestTau = minLag;
      let bestVal = cmndf[minLag];
      for (let tau = minLag + 1; tau <= maxLag; tau++) {
        if (cmndf[tau] < bestVal) {
          bestVal = cmndf[tau];
          bestTau = tau;
        }
      }
      if (bestVal < 0.35) chosen = bestTau;
    }
    if (chosen) {
      const hz = srEff / chosen;
      if (hz >= 75 && hz <= 400) f0Values.push([fi * 10, hz]);
    }
  }

  let f0Median = 0;
  let f0Iqr = 0;
  let f0FirstRatio = 1;
  if (f0Values.length >= 5) {
    const hzSorted = f0Values.map((x) => x[1]).sort((a, b) => a - b);
    f0Median = percentileSorted(hzSorted, 50);
    f0Iqr = percentileSorted(hzSorted, 75) - percentileSorted(hzSorted, 25);
    const first15 = f0Values.filter((x) => x[0] <= 15000).map((x) => x[1]).sort((a, b) => a - b);
    const rest = f0Values.filter((x) => x[0] > 15000).map((x) => x[1]).sort((a, b) => a - b);
    if (first15.length && rest.length) {
      f0FirstRatio = percentileSorted(first15, 50) / Math.max(percentileSorted(rest, 50), 1);
    }
  }

  let rmsSum = 0;
  let rmsCnt = 0;
  for (let fi = 0; fi < nFrames; fi++) {
    if (smoothed[fi]) {
      rmsSum += rms[fi];
      rmsCnt++;
    }
  }
  let rmsCv = 0;
  if (rmsCnt > 3) {
    const meanR = rmsSum / rmsCnt;
    let varSum = 0;
    for (let fi = 0; fi < nFrames; fi++) {
      if (smoothed[fi]) {
        const d = rms[fi] - meanR;
        varSum += d * d;
      }
    }
    rmsCv = Math.sqrt(varSum / rmsCnt) / (meanR + 1e-9);
  }

  let pitchLevel = "balanced";
  if (f0Median !== 0) {
    if (f0Iqr < 14) pitchLevel = "flat";
    else if (f0FirstRatio > 1.16 || f0Iqr > 85) pitchLevel = "high_tense";
  }

  return {
    duration_ms: durationMs,
    effective_speech_ms: effectiveSpeechMs,
    first_speech_latency_ms: firstSpeechLatencyMs,
    speech_segments: speechSegments,
    silence_segments: silenceSegments,
    pause_gaps: pauseGaps,
    valid_pause_count: validPauses.length,
    valid_pause_ratio: validPauseRatio,
    f0_median_hz: Math.round(f0Median * 10) / 10,
    f0_iqr_hz: Math.round(f0Iqr * 10) / 10,
    f0_first_15s_ratio: Math.round(f0FirstRatio * 1000) / 1000,
    pitch_variation_level: pitchLevel,
    rms_cv: Math.round(rmsCv * 1000) / 1000,
  };
}

function encodeMp316kMono(samples, sampleRate = TARGET_WAV_SR, kbps = 32) {
  if (!window.lamejs || typeof window.lamejs.Mp3Encoder !== "function") return null;
  try {
    const encoder = new window.lamejs.Mp3Encoder(1, sampleRate, kbps);
    const n = samples.length;
    const pcm16 = new Int16Array(n);
    for (let i = 0; i < n; i++) {
      const s = Math.max(-1, Math.min(1, samples[i]));
      pcm16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    const blockSize = 1152;
    const chunks = [];
    for (let i = 0; i < n; i += blockSize) {
      const buf = encoder.encodeBuffer(pcm16.subarray(i, i + blockSize));
      if (buf && buf.length > 0) chunks.push(new Int8Array(buf));
    }
    const tail = encoder.flush();
    if (tail && tail.length > 0) chunks.push(new Int8Array(tail));
    if (!chunks.length) return null;
    return new Blob(chunks, { type: "audio/mpeg" });
  } catch {
    return null;
  }
}

function encodeWav16BitMono(samples, sampleRate = TARGET_WAV_SR) {
  const numSamples = samples.length;
  const dataBytes = numSamples * 2;
  const buffer = new ArrayBuffer(44 + dataBytes);
  const view = new DataView(buffer);

  const writeStr = (offset, str) => {
    for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i));
  };

  writeStr(0, "RIFF");
  view.setUint32(4, 36 + dataBytes, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);          // PCM chunk size
  view.setUint16(20, 1, true);           // Linear PCM format
  view.setUint16(22, 1, true);           // Mono
  view.setUint32(24, sampleRate, true);  // Sample rate (16000 Hz)
  view.setUint32(28, sampleRate * 2, true); // Byte rate
  view.setUint16(32, 2, true);           // Block align
  view.setUint16(34, 16, true);          // Bits per sample
  writeStr(36, "data");
  view.setUint32(40, dataBytes, true);

  let offset = 44;
  for (let i = 0; i < numSamples; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    offset += 2;
  }
  return new Blob([buffer], { type: "audio/wav" });
}

async function startMicCapture(onVolume) {
  let stream;
  let ctx;
  try {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error(window.isSecureContext
        ? "当前浏览器不支持麦克风录制，请更换 Chrome、Edge 或 Firefox。"
        : "请使用 localhost、127.0.0.1 或 HTTPS 打开页面，浏览器才允许访问麦克风。");
    }
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });

    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) throw new Error("当前浏览器不支持实时音频分析，请更换现代浏览器重试。");
    ctx = new AudioCtx();
    if (ctx.state === "suspended") await ctx.resume();

    const src = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 64;
    src.connect(analyser);

    // Silent sink keeps AudioWorklet / ScriptProcessor pulling frames with zero speaker echo
    const sinkGain = ctx.createGain();
    sinkGain.gain.value = 0;
    sinkGain.connect(ctx.destination);

    state.pcmChunks = [];
    state.pcmSampleRate = ctx.sampleRate || 48000;

    let pcmNode = null;
    if (ctx.audioWorklet && typeof AudioWorkletNode !== "undefined") {
      try {
        await ctx.audioWorklet.addModule("/static/pcm-recorder-worklet.js");
        pcmNode = new AudioWorkletNode(ctx, "pcm-recorder-processor", {
          numberOfInputs: 1,
          numberOfOutputs: 1,
          channelCount: 1,
        });
        pcmNode.port.onmessage = (e) => {
          if (state.recording && !state.pausedForInterrupt && e.data && e.data.length) {
            state.pcmChunks.push(e.data);
          }
        };
        src.connect(pcmNode);
        pcmNode.connect(sinkGain);
      } catch {
        pcmNode = null;
      }
    }

    if (!pcmNode && typeof ctx.createScriptProcessor === "function") {
      pcmNode = ctx.createScriptProcessor(4096, 1, 1);
      pcmNode.onaudioprocess = (e) => {
        if (!state.recording || state.pausedForInterrupt) return;
        const ch0 = e.inputBuffer.getChannelData(0);
        if (ch0 && ch0.length) {
          state.pcmChunks.push(new Float32Array(ch0));
        }
      };
      src.connect(pcmNode);
      pcmNode.connect(sinkGain);
    }

    if (!pcmNode) {
      throw new Error("当前浏览器不支持 Web Audio PCM 录音，请升级浏览器重试。");
    }

    state.stream = stream;
    state.audioCtx = ctx;
    state.analyser = analyser;
    state.pcmNode = pcmNode;
    state.pcmSinkGain = sinkGain;
    state.recording = true;
    state.recStartMs = Date.now();
    state.micError = null;

    const freqData = new Uint8Array(analyser.frequencyBinCount);
    const loop = () => {
      if (!state.recording) return;
      analyser.getByteFrequencyData(freqData);
      let sum = 0;
      for (let i = 0; i < freqData.length; i++) sum += freqData[i];
      const avg = sum / freqData.length / 255;
      onVolume(avg, freqData);
      state.rafId = requestAnimationFrame(loop);
    };
    loop();
  } catch (error) {
    if (stream) stream.getTracks().forEach((track) => track.stop());
    if (ctx) await ctx.close().catch(() => {});
    state.micError = getMicErrorGuidance(error);
    throw new Error(state.micError.title);
  }
}

function getMicErrorGuidance(error) {
  const name = error?.name || "";
  if (name === "NotAllowedError" || name === "PermissionDeniedError" || name === "SecurityError") {
    return {
      title: "麦克风权限未开启",
      description: "浏览器拒绝了麦克风访问。请点击地址栏左侧的权限图标，将「麦克风」设为允许，再点击下方重试。",
      systemHint: "若没有权限弹窗，请检查系统「设置 → 隐私与安全性 → 麦克风」，开启浏览器访问权限。",
    };
  }
  if (name === "NotFoundError" || name === "DevicesNotFoundError") {
    return {
      title: "没有检测到麦克风",
      description: "请连接耳机或麦克风，确认系统已识别输入设备后重试。",
      systemHint: "连接设备后点击下方「重试麦克风」即可继续练习。",
    };
  }
  if (name === "NotReadableError" || name === "AbortError") {
    return {
      title: "麦克风暂时不可用",
      description: "麦克风可能被其他会议或录音软件占用，请关闭它们后重试。",
      systemHint: "释放麦克风占用后点击下方「重试麦克风」。",
    };
  }
  return {
    title: "无法启动麦克风",
    description: error?.message || "浏览器未能启动录音，请更换浏览器或检查麦克风设置。",
    systemHint: "推荐使用 Firefox、Chrome 或 Edge 进行即兴录音练习。",
  };
}

function renderMicPermissionCard() {
  if (!state.micError) return "";
  return `
    <section class="mic-permission-card" role="alert">
      <strong>${icon("alertTriangle", 17)} ${escapeHtml(state.micError.title)}</strong>
      <p>${escapeHtml(state.micError.description)}</p>
      <p class="mic-permission-system">${escapeHtml(state.micError.systemHint)}</p>
      <div class="mic-permission-actions">
        <button id="btn-mic-retry" class="btn-primary" type="button">${icon("refresh", 17)} 重试麦克风</button>
        <a class="btn-ghost" href="${escapeHtml(window.location.href)}" target="_blank" rel="noopener">在浏览器中打开</a>
      </div>
    </section>
  `;
}

function bindMicRetryButton(retryHandler) {
  const retryBtn = document.getElementById("btn-mic-retry");
  if (retryBtn) {
    retryBtn.onclick = retryHandler;
  }
}

async function stopMicCapture() {
  clearInterval(state.timerId);
  clearInterval(state.flashTimerId);
  clearInterval(state.prepTimerId);
  cancelAnimationFrame(state.rafId);
  const wasRecording = state.recording;
  state.recording = false;
  if (wasRecording) emitAppEvent("recording:stop", {});

  const chunks = state.pcmChunks.slice();
  const srcRate = state.pcmSampleRate || 48000;
  state.pcmChunks = [];

  try {
    if (state.pcmNode) {
      if (state.pcmNode.port) state.pcmNode.port.onmessage = null;
      if ("onaudioprocess" in state.pcmNode) state.pcmNode.onaudioprocess = null;
      state.pcmNode.disconnect();
    }
    if (state.pcmSinkGain) state.pcmSinkGain.disconnect();
  } catch {}

  if (state.stream) state.stream.getTracks().forEach((t) => t.stop());
  if (state.audioCtx) state.audioCtx.close().catch(() => {});

  state.stream = null;
  state.audioCtx = null;
  state.analyser = null;
  state.pcmNode = null;
  state.pcmSinkGain = null;

  if (!chunks.length) return null;
  const merged = mergeFloat32Chunks(chunks);
  if (merged.length < srcRate * 0.4) return null;
  const resampled = await resampleToTargetRate(merged, srcRate, TARGET_WAV_SR);
  try {
    state.lastAcousticsJson = JSON.stringify(analyzePcmAcoustics(resampled, TARGET_WAV_SR));
  } catch {
    state.lastAcousticsJson = null;
  }
  const mp3Blob = encodeMp316kMono(resampled, TARGET_WAV_SR, 32);
  if (mp3Blob && mp3Blob.size >= 512) return mp3Blob;
  return encodeWav16BitMono(resampled, TARGET_WAV_SR);
}

function abortActiveTimers() {
  clearInterval(state.timerId);
  clearInterval(state.flashTimerId);
  clearInterval(state.prepTimerId);
  clearRetryCountdown();
  cancelAnimationFrame(state.rafId);
  if (state.recording) {
    stopMicCapture();
  }
  if (window.speechSynthesis) {
    window.speechSynthesis.cancel();
  }
}

/* ==========================================================================
   ATTEMPT-AWARE SUBMISSION HELPERS (429 keeps the WAV blob for retry)
   ========================================================================== */

function clearRetryCountdown() {
  if (state.retryTickId) {
    clearInterval(state.retryTickId);
    state.retryTickId = null;
  }
}

function isRetryableAnalyzeError(err) {
  if (!err) return false;
  if (!err.status) return true; // network failure
  if (err.status === 409 && err.code === "ANALYSIS_RUNNING") return true;
  if (err.status === 429) return true;
  if (err.status === 502 || err.status === 504) return true;
  if (err.status === 503 && err.code !== "DAILY_BUDGET_EXHAUSTED") return true;
  return false;
}

function makePendingSubmit(blobOrFile, filename, audioSec, err, elapsedMs = 0) {
  const sec = Number(err && err.retryAfter);
  const waitMs = Number.isFinite(sec) && sec > 0 ? Math.min(sec, 300) * 1000 : 0;
  const status = err && err.status ? Number(err.status) : 0;
  const elapsedSec = elapsedMs > 0 ? Math.round(elapsedMs / 1000) : 0;
  return {
    blob: blobOrFile,
    filename,
    audioSec,
    status,
    elapsedSec,
    message: err && err.message ? err.message : "",
    code: err && err.code ? err.code : null,
    retryAfter: Number.isFinite(sec) ? sec : 0,
    retryUntil: waitMs ? Date.now() + waitMs : 0,
  };
}

function retryCardHtml(kind, info) {
  const isWarmup = kind === "warmup";
  const noun = isWarmup ? "热身录音" : "实战录音";
  const status = info && info.status ? Number(info.status) : 0;
  const isQueue = status === 429;
  const isTimeout = status === 504;
  const isStillRunning = info && info.code === "ANALYSIS_RUNNING";
  const isNetworkDrop = !status || /failed to fetch|networkerror|load failed/i.test((info && info.message) || "");
  const waitedText = info && info.elapsedSec > 0 ? `（已等待约 ${info.elapsedSec} 秒）` : "";

  let title = `当前排队较多，你的${noun}已保留`;
  let desc = isWarmup
    ? "不用重新录音：点击下方按钮，会用同一份录音和本次练习凭证重试提交。"
    : "本次 90 秒实战录音已保留；重试成功后仍会正常生成 AI 反馈与切片。";
  if (isTimeout) {
    title = `本次分析超时，你的${noun}已保留`;
    desc = `服务端处理超时${waitedText}，不会重复扣减能量。点击下方按钮可直接用同一份录音重试。`;
  } else if (isStillRunning) {
    title = `AI 仍在后台生成，你的${noun}已保留`;
    desc = "本次分析尚未写回结果，请稍候再点击重试；后台完成后会直接显示评分，不会重复扣减能量。";
  } else if (isNetworkDrop) {
    title = `网络或网关连接中断，你的${noun}已保留`;
    desc = `等待服务端返回时连接意外断开${waitedText}，可能是网关等待超时或网络波动；可直接点击下方按钮重试。`;
  } else if (!isQueue) {
    title = `服务暂时波动，你的${noun}已保留`;
    desc = `本次提交未能完成${waitedText}，点击下方按钮即可用同一份录音重试。`;
  }

  const label = isNetworkDrop ? "异常信息" : "服务端提示";
  const detail = info && info.message ? `${label}：${escapeHtml(info.message)}` : "";
  return `
    <section class="surface-card retry-card" role="status" aria-live="polite" aria-label="提交重试">
      <div class="retry-card-head">${icon("alertTriangle", 17)} ${title}</div>
      <p>${desc}</p>
      ${detail ? `<p class="retry-detail">${detail}</p>` : ""}
      <div class="retry-card-actions">
        <button id="btn-${kind}-retry-submit" class="btn-primary" type="button">${icon("refresh", 17)} 重试提交本次录音</button>
        <button id="btn-${kind}-retry-redo" class="btn-ghost" type="button">${
          isWarmup ? "放弃本次录音，重新录制热身" : "放弃本次录音，重新录制实战"
        }</button>
      </div>
      <p class="muted" style="margin:0;">已保留录音与本次练习凭证，无需重新开始练习。</p>
    </section>`;
}

function bindRetryCard(kind) {
  const info = kind === "warmup" ? state.warmupPendingSubmit : state.practicePendingSubmit;
  if (!info) return;
  const retryBtn = document.getElementById(`btn-${kind}-retry-submit`);
  const redoBtn = document.getElementById(`btn-${kind}-retry-redo`);
  clearRetryCountdown();
  const applyCountdown = () => {
    if (!retryBtn) return;
    const left = Math.ceil(((info.retryUntil || 0) - Date.now()) / 1000);
    if (left > 0) {
      retryBtn.disabled = true;
      retryBtn.innerHTML = `${icon("clock", 17)} 重试提交（${left} 秒后可重试）`;
    } else {
      retryBtn.disabled = false;
      retryBtn.innerHTML = `${icon("refresh", 17)} 重试提交本次录音`;
      clearRetryCountdown();
    }
  };
  applyCountdown();
  if (info.retryUntil && info.retryUntil > Date.now()) {
    state.retryTickId = setInterval(applyCountdown, 250);
  }
  if (retryBtn) {
    retryBtn.onclick = async () => {
      if (retryBtn.disabled || !info.blob) return;
      clearRetryCountdown();
      if (kind === "warmup") {
        await submitWarmupAudio(info.blob, info.filename || "warmup.wav", info.audioSec || 15);
      } else {
        await submitPracticeAudio(info.blob, info.filename || "practice.wav", info.audioSec || 30);
      }
    };
  }
  if (redoBtn) {
    redoBtn.onclick = () => {
      clearRetryCountdown();
      if (kind === "warmup") {
        state.warmupPendingSubmit = null;
        renderWarmup();
      } else {
        state.practicePendingSubmit = null;
        renderPractice();
      }
    };
  }
}

function estimateWaitSeconds(taskType, audioSec) {
  const model = state.bootstrap && state.bootstrap.latency_model;
  const fallback =
    taskType === "warmup"
      ? { base_s: 3.5, per_audio_s: 0.14, scale_factor: 1.08, min_s: 4, max_s: 22 }
      : { base_s: 7.0, per_audio_s: 0.20, scale_factor: 1.08, min_s: 7, max_s: 38 };
  const cfg = (model && model[taskType]) || fallback;
  const sec = Math.max(2, Number(audioSec) || (taskType === "warmup" ? 15 : 30));
  const raw = (cfg.base_s + cfg.per_audio_s * sec) * (cfg.scale_factor || 1.08);
  return Math.round(Math.max(cfg.min_s, Math.min(cfg.max_s, raw)));
}

function sleepMs(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/**
 * A gateway/network drop can cut the HTTP response while the serverless function
 * keeps evaluating. Poll the attempt-keyed result endpoint so the finished
 * feedback is shown instead of being stranded.
 */
const ANALYSIS_RECOVERY_AUTH_EXPIRED = "__analysis_recovery_auth_expired__";

async function recoverAnalyzedResult(kind) {
  if (!state.attemptId) return null;
  const deadline = Date.now() + 55000;
  const isWarmup = kind === "warmup";
  setAnalyzing(
    true,
    isWarmup ? "网络波动，正在取回热身评分…" : "网络波动，正在取回评分结果…",
    [
      "AI 已在后台继续生成，请勿关闭页面…",
      "连接恢复后会自动取回本次结果…",
      "取回后不会重复扣减能量…",
    ],
    Math.max(6, Math.min(55, Math.round((deadline - Date.now()) / 1000)))
  );
  let pollErrors = 0;
  while (Date.now() < deadline) {
    await sleepMs(1500);
    if (!state.attemptId) return null;
    try {
      const res = await apiGet(
        `/api/analysis/result?attempt_id=${encodeURIComponent(state.attemptId)}&kind=${kind}`
      );
      pollErrors = 0;
      if (res && res.status === "done" && res.result) return res.result;
      if (res && (res.status === "failed" || res.status === "none")) return null;
    } catch (e) {
      if (e.status === 401 || e.isAuthExpired) return ANALYSIS_RECOVERY_AUTH_EXPIRED;
      pollErrors += 1;
      if (pollErrors >= 3) return null;
    }
  }
  return null;
}

function finishWarmupAnalysis(res, estSec) {
  state.warmupPendingSubmit = null;
  state.practicePendingSubmit = null;
  hideToast();
  state.warmupResult = res;
  if (state.bootstrap) {
    if (res.profile) state.bootstrap.profile = res.profile;
    if (res.latency_model) state.bootstrap.latency_model = res.latency_model;
    if (res.achievements) state.bootstrap.achievements = res.achievements;
  }
  setAnalyzing(false);
  emitAppEvent("warmup:analyzed", { result: res, estimatedSec: estSec });
  renderWarmup();
  showWarmupRewardModal(res);
}

function finishPracticeAnalysis(res, estSec) {
  state.practicePendingSubmit = null;
  state.warmupPendingSubmit = null;
  hideToast();
  state.feedbackData = res;
  state.lastPracticeAmethystReward = res.amethyst_reward || null;
  state.selectedGood = "";
  state.selectedFocus = "";
  state.reflectionSaved = false;
  if (state.bootstrap) {
    if (res.profile) state.bootstrap.profile = res.profile;
    if (res.latency_model) state.bootstrap.latency_model = res.latency_model;
    if (res.achievements) state.bootstrap.achievements = res.achievements;
  }
  setAnalyzing(false);
  emitAppEvent("practice:analyzed", { result: res, estimatedSec: estSec });
  openFlowView("feedback");
}

function setAnalyzing(show, title = "", steps = [], estimatedSec = 10) {
  if (!show) {
    $overlay.classList.add("hidden");
    clearInterval(setAnalyzing._t);
    return;
  }
  $overlayTitle.textContent = title || "正在聆听你的表达…";
  const totalSec = Math.max(3, Math.round(estimatedSec || 10));
  let remaining = totalSec;

  const updateOverlay = () => {
    const elapsed = totalSec - remaining;
    const progress = Math.min(0.99, elapsed / totalSec);
    const stepIdx = steps.length
      ? Math.min(steps.length - 1, Math.floor(progress * steps.length))
      : 0;
    $overlayStep.textContent = steps[stepIdx] || "梳理节奏与高光片段…";
    if ($overlayCountdown) {
      if (remaining >= 1) {
        $overlayCountdown.textContent = `${remaining}s`;
        $overlayCountdown.classList.remove("is-over");
      } else {
        $overlayCountdown.textContent = "收尾中";
        $overlayCountdown.classList.add("is-over");
      }
    }
  };

  updateOverlay();
  $overlay.classList.remove("hidden");
  clearInterval(setAnalyzing._t);
  setAnalyzing._t = setInterval(() => {
    if (remaining > 0) remaining -= 1;
    updateOverlay();
  }, 1000);
}

/* ==========================================================================
   DUOLINGO-STYLE STAGE REWARD & ACHIEVEMENT MODALS
   ========================================================================== */

function closeRewardModal() {
  if (!$modalRoot) return;
  $modalRoot.classList.add("hidden");
  $modalRoot.removeAttribute("aria-labelledby");
  $modalRoot.innerHTML = "";
}

function showRewardModal(html, bindFn, tone = "") {
  if (!$modalRoot) return;
  const toneAttr = tone ? ` data-modal-tone="${escapeHtml(tone)}"` : "";
  $modalRoot.innerHTML = `<div class="reward-modal" tabindex="-1"${toneAttr}>${html}</div>`;
  $modalRoot.setAttribute("aria-labelledby", "reward-modal-title");
  $modalRoot.classList.remove("hidden");
  if (typeof bindFn === "function") bindFn();
  const dialog = $modalRoot.querySelector(".reward-modal");
  if (dialog) requestAnimationFrame(() => dialog.focus({ preventScroll: true }));
}

function renderAmethystBonusChip(amethystReward) {
  if (!amethystReward || !amethystReward.amethyst_gained) return "";
  return `
    <div class="reward-amethyst-bonus tabular">
      ${cartoonAmethyst(22, false)}
      <span>即席能力值升至 ${amethystReward.new_int}.0 · 获赠 +${amethystReward.amethyst_gained} 紫水晶</span>
    </div>
  `;
}

function showWarmupRewardModal(res) {
  const gain = res.gain || (res.xp_gains && (res.xp_gains.agility || res.xp_gains.composure)) || 6;
  const dimLabel = res.dimension_label || "临场敏捷";
  const newlyUnlocked = Array.isArray(res.newly_unlocked_achievements)
    ? res.newly_unlocked_achievements
    : [];
  const nextBtnText = newlyUnlocked.length
    ? `查看新徽章 (${newlyUnlocked.length}) ${icon("arrowRight", 17)}`
    : `继续 · 进入 90 秒实战 ${icon("arrowRight", 17)}`;
  showRewardModal(
    `
      <div class="reward-medallion">${icon("sparklesFill", 30)}</div>
      <span class="inline-kicker">${icon("check", 14)} 30 秒热身完成</span>
      <div class="reward-score-big tabular">${res.score ?? 88}<small>分</small></div>
      <span class="reward-xp-highlight tabular">+${gain} ${escapeHtml(dimLabel)} XP</span>
      ${renderAmethystBonusChip(res.amethyst_reward)}
      <h3 id="reward-modal-title" class="reward-heading">${escapeHtml(res.badge_title)}</h3>
      <p class="secondary" style="margin:0;">
        ${escapeHtml(res.highlight_metric || "状态已激活，趁热进入 90 秒即兴实战！")}
      </p>
      <button id="btn-modal-go-practice" class="btn-primary" type="button" style="margin-top:6px;">
        ${nextBtnText}
      </button>
    `,
    () => {
      document.getElementById("btn-modal-go-practice").onclick = () => {
        if (newlyUnlocked.length > 0) {
          showAchievementModal(
            newlyUnlocked,
            () => {
              closeRewardModal();
              openFlowView("practice");
            },
            "收下勋章 · 进入 90 秒实战"
          );
        } else {
          closeRewardModal();
          openFlowView("practice");
        }
      };
    }
  );
}

function showLoopXpModal(reflectRes, xpGains, newlyUnlocked, amethystReward = null) {
  const p = reflectRes.profile || (state.bootstrap && state.bootstrap.profile);
  const lv = (p && p.levels) || {
    agility: { level: 1, xp: 0, progress: 0 },
    structure: { level: 1, xp: 0, progress: 0 },
    composure: { level: 1, xp: 0, progress: 0 },
  };
  const gains = xpGains || { agility: 10, structure: 10, composure: 10 };
  const streak = (p && p.current_streak) || 1;

  const rowHtml = (label, obj, gain) => {
    const rawPct = Math.round((obj.progress || 0) * 100);
    const pct = obj.xp > 0 ? Math.max(8, rawPct) : 0;
    return `
      <div class="reward-xp-row">
        <div class="reward-xp-head">
          <span>${label} · Lv.${obj.level}</span>
          <span class="reward-xp-gain tabular">+${gain || 0} XP</span>
        </div>
        <div class="bar-track is-sm">
          <div class="bar-fill" style="width:${pct}%;"></div>
        </div>
      </div>
    `;
  };

  showRewardModal(
    `
      <div class="reward-medallion">${icon("flameFill", 30)}</div>
      <span class="inline-kicker">${icon("check", 14)} 今日 3 分钟闭环达成</span>
      <h3 id="reward-modal-title" class="reward-heading">连续打卡第 ${streak} 天</h3>
      ${renderAmethystBonusChip(amethystReward)}
      <div class="reward-xp-list">
        ${rowHtml("临场敏捷", lv.agility, gains.agility)}
        ${rowHtml("逻辑结构", lv.structure, gains.structure)}
        ${rowHtml("控场稳健", lv.composure, gains.composure)}
      </div>
      <button id="btn-modal-confirm-xp" class="btn-primary" type="button" style="margin-top:4px;">
        ${icon("check", 18)} 确认收下
      </button>
    `,
    () => {
      document.getElementById("btn-modal-confirm-xp").onclick = async () => {
        if (newlyUnlocked && newlyUnlocked.length > 0) {
          showAchievementModal(newlyUnlocked, async () => {
            closeRewardModal();
            await loadBootstrap();
            switchTab("home");
          });
        } else {
          closeRewardModal();
          await loadBootstrap();
          switchTab("home");
        }
      };
    }
  );
}

function showAchievementModal(achievements, onDone, ctaLabel = "收下勋章 · 返回首页") {
  const list = Array.isArray(achievements) ? achievements : [];
  const heroArtHtml =
    list.length === 1
      ? `<div class="reward-badge-hero">${renderAchievementBadge(list[0], { size: 96, forceUnlocked: true })}</div>`
      : `<div class="reward-medallion">${icon("trophyFill", 30)}</div>`;
  const headingText =
    list.length === 1 ? escapeHtml(list[0].title) : `解锁 ${list.length} 项成长徽章`;
  const bodyHtml =
    list.length === 1
      ? `<p class="secondary" style="margin:0;">${escapeHtml(list[0].desc)}</p>`
      : `
        <div class="stack-sm" style="width:100%;margin:2px 0;">
          ${list
            .map(
              (a) => `
            <div class="milestone-item">
              <span class="milestone-item-badge">${renderAchievementBadge(a, { size: 52, compact: true, forceUnlocked: true })}</span>
              <div style="min-width:0;">
                <div style="font-size:14px;font-weight:800;color:var(--ink);">${escapeHtml(a.title)}</div>
                <div style="font-size:12px;color:var(--ink-2);line-height:1.4;">${escapeHtml(a.desc)}</div>
              </div>
            </div>
          `
            )
            .join("")}
        </div>
      `;

  showRewardModal(
    `
      ${heroArtHtml}
      <span class="inline-kicker">${icon("sparklesFill", 14)} 新里程碑解锁</span>
      <h3 id="reward-modal-title" class="reward-heading">${headingText}</h3>
      ${bodyHtml}
      <button id="btn-modal-confirm-ach" class="btn-primary" type="button" style="margin-top:4px;">
        ${icon("check", 18)} ${escapeHtml(ctaLabel)}
      </button>
    `,
    () => {
      document.getElementById("btn-modal-confirm-ach").onclick = onDone;
    },
    "gold"
  );
}

/* ==========================================================================
   DUOLINGO-STYLE ITEM PURCHASE BOTTOM SHEET
   ========================================================================== */

function closePurchaseSheet() {
  if (!$sheetRoot) return;
  $sheetRoot.classList.add("hidden");
  $sheetRoot.removeAttribute("aria-labelledby");
  $sheetRoot.innerHTML = "";
}

function openItemPurchaseSheet(itemKey, opts = {}) {
  if (!$sheetRoot || !state.bootstrap) return;
  const p = state.bootstrap.profile || {};
  const amethysts = Number(p.amethysts ?? 5);
  const energy = Number(p.energy ?? 5);
  const energyMax = Number(p.energy_max ?? 5);
  const shields = Number(p.streak_freeze_left ?? 1);
  const shieldMax = Number(p.streak_freeze_max ?? 2);

  if (itemKey === "amethyst") {
    const score = Number(p.ability_score ?? 1.0);
    const nextInt = Number(p.next_ability_int ?? Math.floor(score) + 1);
    const pct = Math.max(6, Math.round(Number(p.ability_progress ?? 0) * 100));
    $sheetRoot.innerHTML = `
      <div class="bottom-sheet" data-sheet-tone="amethyst" tabindex="-1">
        <span class="sheet-handle" aria-hidden="true"></span>
        <div class="sheet-top-row">
          <span class="sheet-balance tabular">${cartoonAmethyst(20, false)} ${amethysts}</span>
        </div>
        <h3 id="sheet-modal-title" class="sheet-title">
          拥有 <span class="sheet-title-hl">${amethysts} 枚紫水晶</span>
        </h3>
        <div class="sheet-art">${cartoonAmethyst(92, true)}</div>
        <p class="sheet-desc">
          开局默认赠送 5 枚；每次「即席能力值」整数上升（如 1.x → 2.0）均可再获 5 枚紫水晶，可用于兑换能量值与免断签盾牌。
        </p>
        <div style="width:100%;max-width:290px;" class="stack-sm">
          <div class="row-between" style="font-size:12.5px;font-weight:700;color:var(--ink-2);">
            <span>当前即席能力值 ${score.toFixed(1)}</span>
            <span class="tabular">目标 ${nextInt}.0 (+5)</span>
          </div>
          <div class="bar-track is-sm"><div class="bar-fill" style="width:${pct}%;"></div></div>
        </div>
        <button id="btn-sheet-go-practice" class="btn-primary" type="button" style="margin-top:4px;">
          去练习提升能力值
        </button>
        <button id="btn-sheet-dismiss" class="sheet-dismiss-btn" type="button">知道了</button>
      </div>
    `;
    $sheetRoot.setAttribute("aria-labelledby", "sheet-modal-title");
    $sheetRoot.classList.remove("hidden");
    $sheetRoot.onclick = (e) => {
      if (e.target === $sheetRoot) closePurchaseSheet();
    };
    document.getElementById("btn-sheet-go-practice").onclick = () => {
      closePurchaseSheet();
      switchTab("home");
    };
    document.getElementById("btn-sheet-dismiss").onclick = closePurchaseSheet;
    const sheetEl = $sheetRoot.querySelector(".bottom-sheet");
    if (sheetEl) requestAnimationFrame(() => sheetEl.focus({ preventScroll: true }));
    return;
  }

  const isEnergy = itemKey === "energy";
  const missing = isEnergy ? Math.max(0, energyMax - energy) : Math.max(0, shieldMax - shields);
  let selectedQty = isEnergy
    ? (missing > 0 ? Math.max(1, Math.min(missing, amethysts > 0 ? amethysts : missing)) : 0)
    : 1;

  const renderSheetContent = () => {
    const unitPrice = isEnergy ? 1 : 5;
    const totalCost = isEnergy ? selectedQty * unitPrice : unitPrice;
    const isFull = missing <= 0;
    const canAfford = amethysts >= totalCost;
    const disabled = isFull || !canAfford;

    const titleHtml = isEnergy
      ? `补充 <span class="sheet-title-hl">能量值</span>，随时开启 3 分钟练习`
      : `获取 <span class="sheet-title-hl">免断签盾牌</span>，守护你的连续打卡`;

    const artHtml = isEnergy
      ? cartoonEnergy(92, { showcase: true, level: energyMax, max: energyMax })
      : cartoonShield(92, true);

    const ownedMeta = isEnergy
      ? `当前能量 ${energy} / ${energyMax} · 每天 24:00 自动充满`
      : `当前持有 ${shields} / ${shieldMax} 个（最多持有 ${shieldMax} 个）`;

    const descText = isEnergy
      ? "紫水晶可 1:1 兑换能量值。"
      : "遗漏打卡日自动消耗 1 个免断签盾牌守护连续记录，无需手动开启。";

    const qtyBarHtml =
      isEnergy && !isFull
        ? `
          <div class="sheet-qty-bar" aria-label="选择购买能量点数">
            <button id="btn-qty-dec" class="sheet-qty-btn" type="button" ${selectedQty <= 1 ? "disabled" : ""} aria-label="减少 1 点">−</button>
            <span class="sheet-qty-val tabular">+${selectedQty} 点</span>
            <button id="btn-qty-inc" class="sheet-qty-btn" type="button" ${selectedQty >= missing ? "disabled" : ""} aria-label="增加 1 点">+</button>
            ${
              missing > 1 && selectedQty !== missing
                ? `<button id="btn-qty-max" class="sheet-qty-max tabular" type="button">补满 +${missing}</button>`
                : ""
            }
          </div>
        `
        : "";

    let buyBtnLabel = "";
    if (isFull) {
      buyBtnLabel = isEnergy ? `当前能量已满 (${energyMax}/${energyMax})` : `已达持有上限 (${shieldMax}/${shieldMax})`;
    } else if (!canAfford) {
      buyBtnLabel = `紫水晶不足（需 ${totalCost} 枚）`;
    } else if (isEnergy) {
      buyBtnLabel = `使用 ${cartoonAmethyst(18, false)} ${totalCost} 兑换 +${selectedQty} 能量`;
    } else {
      buyBtnLabel = `使用 ${cartoonAmethyst(18, false)} ${totalCost} 购买`;
    }

    $sheetRoot.innerHTML = `
      <div class="bottom-sheet" data-sheet-tone="amethyst" tabindex="-1">
        <span class="sheet-handle" aria-hidden="true"></span>
        <div class="sheet-top-row">
          <span class="sheet-balance tabular">${cartoonAmethyst(20, false)} ${amethysts}</span>
        </div>
        <h3 id="sheet-modal-title" class="sheet-title">${titleHtml}</h3>
        <div class="sheet-art">${artHtml}</div>
        <span class="sheet-owned-meta tabular">${ownedMeta}</span>
        <p class="sheet-desc">${descText}</p>
        ${qtyBarHtml}
        <button id="btn-sheet-buy" class="btn-primary tabular" type="button" ${disabled ? "disabled" : ""} style="margin-top:2px;">
          ${buyBtnLabel}
        </button>
        <button id="btn-sheet-dismiss" class="sheet-dismiss-btn" type="button">暂不需要</button>
      </div>
    `;

    const decBtn = document.getElementById("btn-qty-dec");
    const incBtn = document.getElementById("btn-qty-inc");
    const maxBtn = document.getElementById("btn-qty-max");
    if (decBtn) {
      decBtn.onclick = () => {
        if (selectedQty > 1) {
          selectedQty -= 1;
          renderSheetContent();
        }
      };
    }
    if (incBtn) {
      incBtn.onclick = () => {
        if (selectedQty < missing) {
          selectedQty += 1;
          renderSheetContent();
        }
      };
    }
    if (maxBtn) {
      maxBtn.onclick = () => {
        selectedQty = missing;
        renderSheetContent();
      };
    }

    document.getElementById("btn-sheet-dismiss").onclick = closePurchaseSheet;

    const buyBtn = document.getElementById("btn-sheet-buy");
    if (buyBtn && !disabled) {
      buyBtn.onclick = async () => {
        buyBtn.disabled = true;
        try {
          const res = await apiPostJson("/api/shop/purchase", {
            item_key: itemKey,
            quantity: isEnergy ? selectedQty : 1,
          });
          if (state.bootstrap) {
            state.bootstrap.profile = res.profile;
            state.bootstrap.shop_items = res.shop_items;
          }
          closePurchaseSheet();
          renderTopStatusBar();
          render();
          emitAppEvent("shop:purchased", { result: res });
          showToast(
            isEnergy
              ? `已用 ${res.cost} 枚紫水晶补充 +${res.quantity} 点能量值`
              : `已用 ${res.cost} 枚紫水晶购入 1 个免断签盾牌`
          );
        } catch (e) {
          buyBtn.disabled = false;
          showToast(e.message || "购买失败，请稍后重试");
        }
      };
    }
  };

  renderSheetContent();
  $sheetRoot.setAttribute("aria-labelledby", "sheet-modal-title");
  $sheetRoot.classList.remove("hidden");
  $sheetRoot.onclick = (e) => {
    if (e.target === $sheetRoot) closePurchaseSheet();
  };
  const sheetEl = $sheetRoot.querySelector(".bottom-sheet");
  if (sheetEl) requestAnimationFrame(() => sheetEl.focus({ preventScroll: true }));
}

function sortAchievementsForSummary(list) {
  return (list || []).slice().sort((a, b) => {
    if (Boolean(a.unlocked) !== Boolean(b.unlocked)) return a.unlocked ? -1 : 1;
    const pa = Number(a.progress_pct || 0);
    const pb = Number(b.progress_pct || 0);
    if (pa !== pb) return pb - pa;
    return Number(a.tier || 1) - Number(b.tier || 1);
  });
}

function formatAchProgress(a, { detailed = false } = {}) {
  const isLte = a && a.comparison === "lte";
  const tgt = a.progress_target ?? a.target ?? 1;
  const cur = a.progress_current;

  if (a.unlocked) {
    if (isLte && detailed && cur != null && Number(cur) > 0) {
      return `已解锁 · ${Number(cur).toFixed(1)}s`;
    }
    return "已解锁";
  }

  if (isLte) {
    const tgtLabel = Number.isInteger(Number(tgt)) ? `${Number(tgt)}s` : `${tgt}s`;
    if (cur == null || Number(cur) <= 0) {
      return detailed ? `待挑战 · ≤${tgtLabel}` : `≤${tgtLabel}`;
    }
    const bestLabel = `${Number(cur).toFixed(1)}s`;
    return detailed ? `最佳 ${bestLabel} / ≤${tgtLabel}` : `${bestLabel} / ≤${tgtLabel}`;
  }

  const unit = a.unit || "";
  return `${cur ?? 0} / ${tgt} ${unit}`.trim();
}

function openAchievementTreeSheet(focusBranch = "all", focusKey = null) {
  if (!$sheetRoot) return;
  const achievements =
    (state.view === "weekly" && state.weekly && state.weekly.achievements) ||
    (state.bootstrap && state.bootstrap.achievements) ||
    [];
  const branches =
    (state.view === "weekly" && state.weekly && state.weekly.achievement_branches) ||
    (state.bootstrap && state.bootstrap.achievement_branches) ||
    [
      { key: "streak", title: "习惯连胜", subtitle: "每天三分钟，把表达炼成肌肉记忆", icon: "flame" },
      { key: "fluency", title: "气场流畅", subtitle: "戒除自我贬低，用停顿取代口头禅", icon: "shield" },
      { key: "mastery", title: "巅峰表现", subtitle: "结论先行，追求结构与气场的高光输出", icon: "trophy" },
      { key: "arena", title: "实战图鉴", subtitle: "解锁全题型、绕口令竞速与高压控场，双语游刃有余", icon: "layers" },
      { key: "growth", title: "自省精进", subtitle: "坚持微自省与长期沉淀，完成表达重塑", icon: "sparkles" },
    ];

  let activeBranch = focusBranch || "all";
  const unlockedTotal = achievements.filter((a) => a.unlocked).length;
  const toneAttr = state.view === "weekly" ? "" : ' data-sheet-tone="amethyst"';

  const renderTree = () => {
    const visibleBranches =
      activeBranch === "all" ? branches : branches.filter((br) => br.key === activeBranch);

    const branchBlocksHtml = visibleBranches
      .map((br) => {
        const nodes = achievements.filter((a) => a.branch === br.key);
        const brUnlocked = nodes.filter((a) => a.unlocked).length;
        return `
          <section class="tree-branch">
            <div class="tree-branch-head">
              <div class="tree-branch-title-wrap">
                <span class="tree-branch-icon">${icon(medalIconName(br.icon), 16)}</span>
                <div>
                  <div class="tree-branch-title">${escapeHtml(br.title)}</div>
                  <div class="tree-branch-sub">${escapeHtml(br.subtitle)}</div>
                </div>
              </div>
              <span class="tree-branch-count tabular">${brUnlocked}/${nodes.length}</span>
            </div>
            <div class="tree-nodes">
              ${nodes
                .map((a, idx) => {
                  const tierLabel = TIER_LABELS[a.tier] || "入门";
                  const pct = a.unlocked ? 100 : Math.max(0, Math.min(100, Number(a.progress_pct || 0)));
                  const isFocused = focusKey && a.key === focusKey;
                  return `
                    <div class="tree-node ${a.unlocked ? "unlocked" : ""} ${isFocused ? "is-focused" : ""}" data-tree-key="${escapeHtml(a.key)}">
                      <div class="tree-rail">
                        <div class="tree-node-badge">
                          ${renderAchievementBadge(a, { size: 58, compact: true })}
                        </div>
                        ${idx < nodes.length - 1 ? `<span class="tree-line ${a.unlocked ? "is-lit" : ""}" aria-hidden="true"></span>` : ""}
                      </div>
                      <div class="tree-node-body">
                        <div class="tree-node-head">
                          <strong class="tree-node-title">${escapeHtml(a.title)}</strong>
                          <span class="tree-tier-tag is-t${a.tier || 1}">${tierLabel}</span>
                        </div>
                        <div class="tree-node-desc">${escapeHtml(a.desc)}</div>
                        <div class="tree-node-prog-row">
                          <div class="bar-track is-xs"><div class="bar-fill" style="width:${pct}%;"></div></div>
                          <span class="tree-node-prog-text tabular">${escapeHtml(formatAchProgress(a, { detailed: true }))}</span>
                        </div>
                      </div>
                    </div>
                  `;
                })
                .join("")}
            </div>
          </section>
        `;
      })
      .join("");

    $sheetRoot.innerHTML = `
      <div class="bottom-sheet is-tree-sheet"${toneAttr} tabindex="-1">
        <span class="sheet-handle" aria-hidden="true"></span>
        <div class="tree-sheet-header">
          <div style="text-align:left;">
            <h3 id="sheet-modal-title" class="tree-sheet-title">成就树</h3>
            <span class="muted tabular">已解锁 ${unlockedTotal} / ${achievements.length} 项</span>
          </div>
          <button id="btn-tree-close" class="icon-btn" type="button" aria-label="关闭成就树" style="margin-left:0;margin-right:-10px;">
            ${icon("x", 20)}
          </button>
        </div>
        <div class="tree-filter-bar" role="tablist" aria-label="成就树分支筛选">
          <button class="tree-filter-pill ${activeBranch === "all" ? "is-active" : ""}" data-branch-tab="all" type="button">全部 (${achievements.length})</button>
          ${branches
            .map(
              (br) =>
                `<button class="tree-filter-pill ${activeBranch === br.key ? "is-active" : ""}" data-branch-tab="${escapeHtml(br.key)}" type="button">${escapeHtml(br.title)}</button>`
            )
            .join("")}
        </div>
        <div class="tree-scroll-body">
          ${branchBlocksHtml}
        </div>
      </div>
    `;

    const closeBtn = document.getElementById("btn-tree-close");
    if (closeBtn) closeBtn.onclick = closePurchaseSheet;
    $sheetRoot.querySelectorAll("[data-branch-tab]").forEach((btn) => {
      btn.onclick = () => {
        activeBranch = btn.dataset.branchTab;
        focusKey = null;
        renderTree();
      };
    });

    if (focusKey) {
      const targetNode = $sheetRoot.querySelector(`[data-tree-key="${focusKey}"]`);
      if (targetNode) {
        requestAnimationFrame(() => targetNode.scrollIntoView({ behavior: "smooth", block: "center" }));
      }
    }
  };

  renderTree();
  $sheetRoot.setAttribute("aria-labelledby", "sheet-modal-title");
  $sheetRoot.classList.remove("hidden");
  $sheetRoot.onclick = (e) => {
    if (e.target === $sheetRoot) closePurchaseSheet();
  };
  const sheetEl = $sheetRoot.querySelector(".bottom-sheet");
  if (sheetEl) requestAnimationFrame(() => sheetEl.focus({ preventScroll: true }));
}

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && $sheetRoot && !$sheetRoot.classList.contains("hidden")) {
    closePurchaseSheet();
  }
});

/* ==========================================================================
   PERSISTENT BORDERLESS TOP STATUS BAR
   ========================================================================== */

function renderTopStatusBar() {
  if (!$topBar) return;
  const isLessonFlow = state.view === "warmup" || state.view === "practice" || state.view === "feedback";
  if (isLessonFlow || !state.bootstrap) {
    $topBar.classList.add("hidden");
    return;
  }

  $topBar.classList.remove("hidden");
  const p = state.bootstrap.profile || {};
  const amethysts = Number(p.amethysts ?? 5);

  if (state.view === "mine") {
    // Keep top-left brand lockup consistent across all tabs; right side shows only amethyst count
    $topBar.classList.add("is-mine-bar");
    $topBar.innerHTML = `
      <div class="brand-lockup">
        <span class="brand-mark" aria-hidden="true">${icon("brandWave", 22)}</span>
        <span class="brand-title">即席</span>
      </div>
      <button id="hud-amethyst-btn" class="hud-stat is-amethyst tabular" type="button" title="当前紫水晶数量" aria-label="当前紫水晶 ${amethysts} 枚">
        <span class="hud-icon-wrap">${cartoonAmethyst(24, false)}</span>
        <span>${amethysts}</span>
      </button>
    `;
    const amBtn = document.getElementById("hud-amethyst-btn");
    if (amBtn) amBtn.onclick = () => openItemPurchaseSheet("amethyst");
    return;
  }

  $topBar.classList.remove("is-mine-bar");
  const abilityScore = Number(p.ability_score ?? 1.0);
  const doneToday = Boolean(p.completed_today);
  const streak = Number(p.current_streak ?? 0);
  const hasStreak = streak > 0;
  const energy = Number(p.energy ?? 5);
  const energyMax = Number(p.energy_max ?? 5);
  const shields = Number(p.streak_freeze_left ?? 1);
  const shieldMax = Number(p.streak_freeze_max ?? 2);

  $topBar.innerHTML = `
    <div class="brand-lockup">
      <span class="brand-mark" aria-hidden="true">${icon("brandWave", 22)}</span>
      <span class="brand-title">即席</span>
    </div>
    <div class="hud-row">
      <button id="hud-ability-btn" class="hud-stat is-ability tabular" type="button" title="即席能力值（三项表达能力均值）" aria-label="即席能力值 ${abilityScore.toFixed(1)}">
        <span class="hud-icon-wrap">${cartoonAbility(25, false)}</span>
        <span>${abilityScore.toFixed(1)}</span>
      </button>
      <button id="hud-streak-btn" class="hud-stat ${doneToday && hasStreak ? "is-streak-active" : ""} tabular" type="button" title="连续打卡天数" aria-label="连续打卡 ${streak} 天">
        <span class="hud-icon-wrap">
          ${cartoonFlame(23, { active: doneToday && hasStreak })}
          ${!doneToday ? '<span class="hud-dot" aria-hidden="true"></span>' : ""}
        </span>
        <span>${streak}</span>
      </button>
      <button id="hud-energy-btn" class="hud-stat ${energy >= 5 ? "is-energy" : "is-energy-low"} tabular" type="button" title="能量值（每天 24:00 自动充满，单次练习消耗 5 点）" aria-label="当前能量值 ${energy}/${energyMax}">
        <span class="hud-icon-wrap">${cartoonEnergy(26, { level: energy, max: energyMax })}</span>
        <span>${energy}/${energyMax}</span>
      </button>
    </div>
  `;

  document.getElementById("hud-ability-btn").onclick = () => {
    const nextInt = Number(p.next_ability_int ?? Math.floor(abilityScore) + 1);
    showToast(`即席能力值 ${abilityScore.toFixed(1)} · 升至 ${nextInt}.0 可获 5 枚紫水晶`, 3200);
  };
  document.getElementById("hud-streak-btn").onclick = () => {
    showToast(`已连续打卡 ${streak} 天 · 免断签盾牌 ${shields}/${shieldMax}`, 2800);
  };
  document.getElementById("hud-energy-btn").onclick = () => {
    openItemPurchaseSheet("energy");
  };
}

/* ==========================================================================
   NAVIGATION & BOOTSTRAP
   ========================================================================== */

let _bootstrapPromise = null;
let _bootstrapSeq = 0;
const BOOTSTRAP_STALE_MS = 15000;

function _mineDataSignature(b) {
  if (!b) return "";
  try {
    return JSON.stringify({
      p: b.profile || {},
      s: b.shop_items || [],
      a: (b.achievements || []).map((x) => [x.key, x.unlocked, x.progress_current, x.progress_pct]),
    });
  } catch {
    return "";
  }
}

function _applyBootstrapData(data, syncCombo) {
  state.bootstrap = data;
  state.lastKnownDate = toLocalDateIso(new Date());
  state.lastBootstrapAt = Date.now();
  if (!state.activeCombo || syncCombo) {
    state.activeCombo = {
      warmup: state.bootstrap.daily_combo.warmup,
      practice: state.bootstrap.daily_combo.practice,
    };
  }
  renderTopStatusBar();
  emitAppEvent("bootstrap", { bootstrap: state.bootstrap });
}

async function loadBootstrap(syncCombo = false) {
  if (_bootstrapPromise && !syncCombo) {
    return _bootstrapPromise;
  }
  const seq = ++_bootstrapSeq;
  const req = (async () => {
    const data = await apiGet("/api/bootstrap");
    if (seq !== _bootstrapSeq) return state.bootstrap;
    _applyBootstrapData(data, syncCombo);
    return data;
  })();
  _bootstrapPromise = req;
  try {
    return await req;
  } finally {
    if (_bootstrapPromise === req) _bootstrapPromise = null;
  }
}

function _revalidateMineInBackground() {
  const prevSig = _mineDataSignature(state.bootstrap);
  loadBootstrap()
    .then(() => {
      if (state.view !== "mine") return;
      if ($sheetRoot && !$sheetRoot.classList.contains("hidden")) return;
      if ($modalRoot && !$modalRoot.classList.contains("hidden")) return;
      if (_mineDataSignature(state.bootstrap) === prevSig) return;
      const scrollTop = $root ? $root.scrollTop : 0;
      const itemsRow = document.getElementById("mine-items-row");
      const achRow = document.getElementById("mine-achievements-row");
      const itemsLeft = itemsRow ? itemsRow.scrollLeft : 0;
      const achLeft = achRow ? achRow.scrollLeft : 0;
      renderMine();
      if ($root) $root.scrollTop = scrollTop;
      const nextItemsRow = document.getElementById("mine-items-row");
      const nextAchRow = document.getElementById("mine-achievements-row");
      if (nextItemsRow) nextItemsRow.scrollLeft = itemsLeft;
      if (nextAchRow) nextAchRow.scrollLeft = achLeft;
    })
    .catch(() => {});
}

function syncShellView(view) {
  if ($shell) $shell.dataset.view = view;
}

async function switchTab(tab) {
  abortActiveTimers();
  closePurchaseSheet();
  // Leaving a flow drops any queued 429 retry blobs (in-memory only).
  state.warmupPendingSubmit = null;
  state.practicePendingSubmit = null;
  state.lastAcousticsJson = null;
  state.tab = tab;
  state.view = tab;
  syncShellView(tab);
  document.querySelectorAll(".nav-btn").forEach((b) => {
    const isActive = b.dataset.tab === tab;
    b.classList.toggle("active", isActive);
    if (isActive) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  $nav.classList.remove("hidden");
  $root.classList.remove("no-nav");
  renderTopStatusBar();

  if (tab === "weekly") {
    $root.innerHTML = `<div class="empty-state"><div class="spinner"></div><div class="muted">汇总本周练习进步…</div></div>`;
    try {
      state.weekly = await apiGet("/api/weekly-report");
      emitAppEvent("weekly:loaded", { weekly: state.weekly });
    } catch (e) {
      showToast(`加载周报失败：${e.message}`);
    }
  } else if (tab === "mine") {
    if (!state.bootstrap) {
      $root.innerHTML = `<div class="empty-state"><div class="spinner"></div><div class="muted">加载我的页面…</div></div>`;
      try {
        await loadBootstrap();
      } catch (e) {
        showToast(`加载失败：${e.message}`);
      }
    } else {
      render();
      const nowIso = toLocalDateIso(new Date());
      const isStale =
        !state.lastBootstrapAt ||
        Date.now() - state.lastBootstrapAt >= BOOTSTRAP_STALE_MS ||
        state.lastKnownDate !== nowIso;
      if (isStale) {
        _revalidateMineInBackground();
      }
      return;
    }
  }
  render();
}

function openFlowView(view) {
  abortActiveTimers();
  closePurchaseSheet();
  state.view = view;
  syncShellView(view);
  $nav.classList.add("hidden");
  $root.classList.add("no-nav");
  renderTopStatusBar();
  render();
}

/* ==========================================================================
   RENDER DISPATCHER
   ========================================================================== */

function render() {
  syncShellView(state.view);
  renderTopStatusBar();
  switch (state.view) {
    case "home":
      renderHome();
      break;
    case "weekly":
      renderWeekly();
      break;
    case "mine":
      renderMine();
      break;
    case "warmup":
      renderWarmup();
      break;
    case "practice":
      renderPractice();
      break;
    case "feedback":
      renderFeedback();
      break;
  }
  $root.scrollTop = 0;
  emitAppEvent("render", { view: state.view, tab: state.tab });
}

function handleRecordingError(error) {
  if (state.micError) {
    render();
    const card = $root.querySelector(".mic-permission-card");
    if (card) card.scrollIntoView({ behavior: "smooth", block: "nearest" });
  } else {
    showToast(error?.message || "录音启动失败，请重试。", 5000);
  }
}

/* ==========================================================================
   01 · HOME VIEW (今日 3 分钟)
   ========================================================================== */

function renderHome() {
  const b = state.bootstrap;
  if (!b) return;
  const p = b.profile;
  const combo = b.daily_combo;
  const doneToday = p.completed_today;
  const ringCircumference = 138.2;
  const ringDash = doneToday ? ringCircumference : 46;
  const lv = p.levels;
  const rerollLeft = typeof b.reroll_remaining === "number" ? b.reroll_remaining : 1;
  const tipHidden = isTipHidden();
  const energy = Number(p.energy ?? 5);
  const energyMax = Number(p.energy_max ?? 5);
  const energyCost = Number(p.practice_energy_cost ?? 5);
  const hasEnoughEnergy = energy >= energyCost;

  const wMeta = modeUi(combo.warmup.code, combo.warmup.name);
  const pMeta = modeUi(combo.practice.code, combo.practice.name);

  $root.innerHTML = `
    <section class="unit-banner">
      <div class="unit-banner-copy">
        <span class="unit-banner-kicker">
          ${doneToday ? `${icon("check", 13)} 今日已点亮 · 可再练` : "今日 3 分钟闭环"}
        </span>
        <h2 class="unit-banner-title"><span>${escapeHtml(wMeta.shortName)}</span>${icon("arrowRight", 17)}<span>${escapeHtml(pMeta.shortName)}</span></h2>
        <p class="unit-banner-sub">不背稿 · 练结构 · 听高光片段</p>
      </div>
      <div class="unit-ring-box" aria-label="今日 3 分钟能量环">
        <svg class="unit-ring-svg" viewBox="0 0 54 54" aria-hidden="true">
          <circle cx="27" cy="27" r="22" fill="none" stroke="rgba(250,248,244,0.28)" stroke-width="5"></circle>
          <circle cx="27" cy="27" r="22" fill="none" stroke="#FAF8F4"
            stroke-width="5" stroke-linecap="round"
            stroke-dasharray="${ringDash} ${ringCircumference}"></circle>
        </svg>
        <div class="unit-ring-label tabular">
          ${doneToday ? icon("check", 20) : "3m"}
        </div>
      </div>
    </section>

    <section class="section-block">
      <div class="row-between">
        <h3 class="section-kicker">今日路线</h3>
        <button id="btn-reroll-combo" class="text-action" type="button" ${rerollLeft <= 0 ? "disabled" : ""} title="${rerollLeft > 0 ? "每天可随机切换 1 次今日科目" : "今日换一换次数已用完"}">
          ${icon(rerollLeft > 0 ? "refresh" : "check", 14)}
          ${rerollLeft > 0 ? "换一换" : "今日已换"}
        </button>
      </div>

      <div class="quest-path" aria-label="今日三步练习">
        <div class="quest-node ${doneToday ? "is-done" : "is-current"}">
          <div class="quest-slot">
            ${!doneToday ? '<span class="quest-ring-halo" aria-hidden="true"></span>' : ""}
            <div class="quest-disc">${icon(doneToday ? "check" : wMeta.icon, 23)}</div>
          </div>
          <span class="quest-time tabular">30s 热身</span>
          <span class="quest-name">${escapeHtml(wMeta.shortName)}</span>
        </div>
        <div class="quest-connector ${doneToday ? "is-done" : ""}" aria-hidden="true">${icon("chevronRight", 16)}</div>
        <div class="quest-node ${doneToday ? "is-done" : "is-locked"}">
          <div class="quest-slot">
            <div class="quest-disc">${icon(doneToday ? "check" : pMeta.icon, 23)}</div>
          </div>
          <span class="quest-time tabular">90s 实战</span>
          <span class="quest-name">${escapeHtml(pMeta.shortName)}</span>
        </div>
        <div class="quest-connector ${doneToday ? "is-done" : ""}" aria-hidden="true">${icon("chevronRight", 16)}</div>
        <div class="quest-node ${doneToday ? "is-done" : "is-locked"}">
          <div class="quest-slot">
            <div class="quest-disc">${icon(doneToday ? "check" : "sparkles", 23)}</div>
          </div>
          <span class="quest-time tabular">60s 复盘</span>
          <span class="quest-name">切片自省</span>
        </div>
      </div>

      <button id="btn-start-daily" class="btn-primary ${hasEnoughEnergy ? "" : "is-energy-low"}" type="button">
        ${
          hasEnoughEnergy
            ? `${icon("mic", 18)} ${doneToday ? "再来一轮今日练习" : "开始今日 3 分钟"}`
            : `${cartoonEnergy(22, { level: energy, max: energyMax })} 能量不足 (${energy}/${energyMax}) · 点击补充`
        }
      </button>
      ${
        hasEnoughEnergy
          ? `<p class="start-energy-note tabular">开始即消耗 ${energyCost} 点能量 · 每天 24:00 自动充满</p>`
          : ""
      }
    </section>

    <hr class="section-divider" />

    <section class="section-block">
      <div class="row-between">
        <h3 class="section-kicker">表达能力成长</h3>
        <span class="muted tabular">能力均值 ${Number(p.ability_score ?? 1.0).toFixed(1)}</span>
      </div>
      <div class="ability-list">
        ${renderAbilityRow("临场敏捷", lv.agility, "bolt")}
        ${renderAbilityRow("逻辑结构", lv.structure, "layers")}
        ${renderAbilityRow("控场稳健", lv.composure, "shield")}
      </div>
    </section>

    ${
      tipHidden
        ? `<button id="btn-toggle-tip" class="tip-restore-btn" type="button">
             ${icon("bulb", 15)} 显示每日表达贴士
           </button>`
        : `<section class="tip-strip">
             <span class="tip-strip-icon">${icon("bulb", 17)}</span>
             <span class="tip-strip-text">${escapeHtml(cleanTipText(combo.tip))}</span>
             <button id="btn-toggle-tip" class="text-action is-muted" type="button" aria-label="隐藏每日贴士" title="隐藏每日贴士" style="min-height:28px;padding:2px 6px;">
               ${icon("eyeOff", 14)} 隐藏
             </button>
           </section>`
    }
  `;

  document.getElementById("btn-reroll-combo").onclick = async () => {
    const btn = document.getElementById("btn-reroll-combo");
    if (btn.disabled) return;
    btn.disabled = true;
    try {
      const res = await apiPostJson("/api/daily-combo/reroll", {});
      state.bootstrap.daily_combo = res.daily_combo;
      state.bootstrap.reroll_remaining = res.reroll_remaining;
      state.activeCombo = {
        warmup: res.daily_combo.warmup,
        practice: res.daily_combo.practice,
      };
      state.warmupResult = null;
      renderHome();
      showToast("已随机切换今日练习科目");
    } catch (e) {
      btn.disabled = false;
      showToast(e.message || "今日换一换次数已用完");
    }
  };

  document.getElementById("btn-toggle-tip").onclick = () => {
    setTipHidden(!tipHidden);
    renderHome();
  };

  document.getElementById("btn-start-daily").onclick = async () => {
    const startBtn = document.getElementById("btn-start-daily");
    if (!hasEnoughEnergy) {
      openItemPurchaseSheet("energy", { blockedReason: true });
      return;
    }
    startBtn.disabled = true;
    try {
      const startRes = await apiPostJson("/api/practice/start", {});
      // Attempt token: must accompany both warmup and practice analyze uploads.
      state.attemptId =
        startRes.attempt_id ||
        startRes.attemptId ||
        (startRes.attempt && startRes.attempt.id) ||
        null;
      state.attemptExpiresAt = startRes.attempt_expires_at || startRes.attemptExpiresAt || null;
      state.warmupPendingSubmit = null;
      state.practicePendingSubmit = null;
      if (state.bootstrap) {
        state.bootstrap.profile = startRes.profile;
        state.bootstrap.shop_items = startRes.shop_items;
      }
      renderTopStatusBar();
      emitAppEvent("practice:started", { result: startRes });
      state.activeCombo = { warmup: combo.warmup, practice: combo.practice };
      state.warmupResult = null;
      state.feedbackData = null;
      openFlowView("warmup");
    } catch (e) {
      startBtn.disabled = false;
      if (e.status === 401 || e.isAuthExpired) return;
      const detail = e.message || "";
      const isEnergyError =
        e.code === "ENERGY_INSUFFICIENT" || /能量/.test(detail) || (!e.code && e.status === 409 && /能量值不足/.test(detail));
      if (e.status === 409 && isEnergyError) {
        await loadBootstrap().catch(() => {});
        renderHome();
        openItemPurchaseSheet("energy", { blockedReason: true });
      } else {
        // ATTEMPT_BUSY (人数较多), rate limits, or other conflicts: never open the energy sheet.
        const wait = Number(e.retryAfter);
        const msg =
          Number.isFinite(wait) && wait > 0 && !/秒/.test(detail)
            ? `${detail || "当前练习人数较多，请稍后再试"}（约 ${Math.ceil(wait)} 秒后可重试）`
            : detail || "无法开始练习，请重试";
        showToast(msg, e.status === 429 || e.status === 409 ? 4200 : 2600);
      }
    }
  };
}

function renderAbilityRow(name, obj, iconName) {
  const rawPct = Math.round((obj.progress || 0) * 100);
  const pct = obj.xp > 0 ? Math.max(8, rawPct) : 0;
  return `
    <div class="ability-row">
      <span class="ability-icon">${icon(iconName, 20)}</span>
      <div class="ability-body">
        <div class="ability-head">
          <span class="ability-name">${name}</span>
          <span class="ability-meta tabular">Lv.${obj.level} · ${obj.xp} XP</span>
        </div>
        <div class="bar-track">
          <div class="bar-fill" style="width:${pct}%;"></div>
        </div>
      </div>
    </div>
  `;
}

/* ==========================================================================
   02 · WARM-UP VIEW (30 秒破冰 & 瞬时正反馈 — 纯串行不可跳过)
   ========================================================================== */

function renderWarmup() {
  const w = state.activeCombo.warmup;
  const wMeta = modeUi(w.code, w.name);
  const res = state.warmupResult;
  const pending = !res ? state.warmupPendingSubmit : null;
  state.cardIndex = 0;
  state.cardTimestampsMs = [];
  state.elapsedSec = 0;

  let stageHtml = "";
  if (w.code === "M01") {
    const first = w.cards[0];
    stageHtml = `
      <span id="m01-counter" class="inline-kicker is-muted tabular">第 1 / ${w.cards.length} 张 · 立刻喊出无关词</span>
      <div class="flash-medallion">
        <div id="m01-emoji" class="flash-emoji">${first.emoji}</div>
      </div>
      <h2 id="m01-word" class="flash-word">${escapeHtml(first.word)}</h2>
      <p class="muted" style="margin:0;max-width:260px;">
        避开原词，每 2.5 秒闪现一张，脱口说出任意无关词
      </p>
      <div class="bar-track is-sm" style="max-width:220px;margin-top:4px;">
        <div id="m01-cadence" class="bar-fill" style="width:10%;"></div>
      </div>
    `;
  } else if (w.code === "M24") {
    stageHtml = `
      <span class="inline-kicker is-muted">${icon("wind", 15)} ${escapeHtml(w.title || "落地收尾朗读")}</span>
      <div class="sentence-list" id="m24-list">
        ${(w.sentences || [])
          .map((s, i) => `<div class="sentence-item ${i === 0 ? "active" : ""}" data-sidx="${i}">${i + 1}. ${escapeHtml(s)}</div>`)
          .join("")}
      </div>
      <div id="m24-cue" class="breath-cue">${icon("wind", 15)} 每句末尾把气吐尽，停顿 1 秒再读下一句</div>
    `;
  } else {
    const reps = Math.max(1, Number(w.target_reps || 3));
    const isLong = (w.text || "").length > 34;
    stageHtml = `
      <span class="inline-kicker is-muted">${icon("mouth", 15)} ${escapeHtml(w.title || "绕口令聚焦")}</span>
      <h2 class="twister-text ${isLong ? "is-long" : ""}">${escapeHtml(w.text)}</h2>
      <div class="rep-dots" aria-label="连读 ${reps} 遍提示">
        ${Array.from({ length: reps }, (_, idx) => `<span class="rep-dot tabular">${idx + 1}</span>`).join("")}
      </div>
      <p class="muted" style="margin:0;">30 秒内清晰连读 ${reps} 遍，重在字字清楚</p>
    `;
  }

  $root.innerHTML = `
    <header class="lesson-bar">
      <button id="btn-w-back" class="icon-btn" type="button" aria-label="返回">${icon("arrowLeft", 21)}</button>
      <div class="lesson-progress-track" aria-label="练习进度 1/3">
        <div class="lesson-progress-fill" style="width:${res ? 50 : 33}%;"></div>
      </div>
      <span id="w-timer" class="lesson-status tabular">${icon("clock", 16)} 00:30</span>
    </header>

    <div class="inline-kicker">
      ${icon(wMeta.icon, 16)} 30 秒热身 · ${escapeHtml(wMeta.name)}
    </div>

    <div class="${res ? "" : "stage-center"}">
      <section class="stage-card">
        ${stageHtml}
      </section>
    </div>

    ${
      res
        ? `
      <section class="surface-card is-accent stack-sm">
        <div class="row-between">
          <span class="inline-kicker">${icon("sparklesFill", 15)} ${res.score ?? 88} 分 · ${escapeHtml(res.highlight_metric)}</span>
          ${res.gain ? `<span class="reward-xp-highlight tabular">+${res.gain} ${escapeHtml(res.dimension_label || "敏捷")} XP</span>` : ""}
        </div>
        <div style="font-size:16px;font-weight:800;color:var(--ink);">
          ${escapeHtml(res.badge_title)}
        </div>
        <p class="secondary" style="margin:0;">${escapeHtml(res.detail)}</p>
        <button id="btn-go-practice" class="btn-primary" type="button" style="margin-top:4px;">
          进入 90 秒实战 ${icon("arrowRight", 17)}
        </button>
      </section>
    `
        : pending
          ? retryCardHtml("warmup", pending)
        : `
      ${renderMicPermissionCard()}

      <div class="stage-footer">
        <div class="waveform" id="w-wave">
          ${Array.from({ length: 17 }, () => `<div class="wave-bar"></div>`).join("")}
        </div>
        <button id="btn-w-record" class="btn-primary" type="button">
          ${icon("mic", 18)} 开始 30 秒热身
        </button>
      </div>
    `
    }
  `;

  document.getElementById("btn-w-back").onclick = () => switchTab(state.tab);

  if (res) {
    document.getElementById("btn-go-practice").onclick = () => openFlowView("practice");
    return;
  }

  if (pending) {
    bindRetryCard("warmup");
    return;
  }

  const startOrStopWarmup = async () => {
    if (!state.recording) {
      try {
        await beginWarmupRecording(w);
      } catch (e) {
        handleRecordingError(e);
      }
    } else {
      await finishWarmupRecording();
    }
  };

  document.getElementById("btn-w-record").onclick = startOrStopWarmup;
  bindMicRetryButton(startOrStopWarmup);
}

async function beginWarmupRecording(w) {
  const bars = Array.from(document.querySelectorAll("#w-wave .wave-bar"));
  const waveEl = document.getElementById("w-wave");
  const timerEl = document.getElementById("w-timer");
  const recBtn = document.getElementById("btn-w-record");

  state.cardIndex = 0;
  state.cardTimestampsMs = [0];
  state.elapsedSec = 0;

  await startMicCapture((vol, freq) => {
    bars.forEach((bar, i) => {
      const v = (freq[i % freq.length] || 0) / 255;
      const h = Math.max(6, Math.round(8 + v * 28));
      bar.style.height = `${h}px`;
    });
  });

  waveEl.classList.add("recording");
  recBtn.innerHTML = `${icon("stop", 17)} 结束热身`;
  emitAppEvent("recording:start", { stage: "warmup", code: w.code });

  if (w.code === "M01") {
    const intervalMs = w.interval_ms || 2500;
    let tickStart = Date.now();
    state.flashTimerId = setInterval(() => {
      const since = Date.now() - tickStart;
      const bar = document.getElementById("m01-cadence");
      if (bar) bar.style.width = `${Math.min(100, Math.round((since / intervalMs) * 100))}%`;
      if (since >= intervalMs) {
        tickStart = Date.now();
        state.cardIndex = (state.cardIndex + 1) % w.cards.length;
        state.cardTimestampsMs.push(Date.now() - state.recStartMs);
        const card = w.cards[state.cardIndex];
        const cEl = document.getElementById("m01-counter");
        const eEl = document.getElementById("m01-emoji");
        const wEl = document.getElementById("m01-word");
        if (cEl) cEl.textContent = `第 ${state.cardIndex + 1} / ${w.cards.length} 张 · 立刻喊出无关词`;
        if (eEl) eEl.textContent = card.emoji;
        if (wEl) wEl.textContent = card.word;
      }
    }, 100);
  } else if (w.code === "M24") {
    const total = (w.sentences || []).length || 4;
    const perSec = Math.max(4, Math.floor(28 / total));
    state.flashTimerId = setInterval(() => {
      const activeIdx = Math.min(total - 1, Math.floor(state.elapsedSec / perSec));
      document.querySelectorAll("#m24-list .sentence-item").forEach((el, i) => {
        el.classList.toggle("active", i === activeIdx);
      });
    }, 400);
  }

  state.timerId = setInterval(async () => {
    state.elapsedSec += 1;
    const left = Math.max(0, 30 - state.elapsedSec);
    if (timerEl) timerEl.innerHTML = `${icon("clock", 16)} ${formatMMSS(left)}`;
    emitAppEvent("recording:tick", { stage: "warmup", elapsedSec: state.elapsedSec, leftSec: left });
    if (left <= 0) {
      await finishWarmupRecording();
    }
  }, 1000);
}

async function finishWarmupRecording() {
  const audioSec = Math.max(2, state.elapsedSec);
  const blob = await stopMicCapture();
  if (!blob || blob.size < 512) {
    showToast("录音时间过短，请至少发声 2 秒再结束。");
    renderWarmup();
    return;
  }
  await submitWarmupAudio(blob, blob.type === "audio/mpeg" ? "warmup.mp3" : "warmup.wav", audioSec);
}

async function submitWarmupAudio(blobOrFile, filename, audioSec = 15) {
  if (!state.activeCombo || !state.activeCombo.warmup) return;
  const w = state.activeCombo.warmup;
  const existingPending = state.warmupPendingSubmit;
  // Preserve the exact events & client acoustics captured when this recording finished.
  const events = existingPending && existingPending.events
    ? existingPending.events
    : { card_timestamps_ms: (state.cardTimestampsMs || []).slice() };
  const acousticsJson =
    existingPending && existingPending.acousticsJson !== undefined
      ? existingPending.acousticsJson
      : state.lastAcousticsJson || null;
  if (!existingPending) state.lastAcousticsJson = null;
  const estSec = estimateWaitSeconds("warmup", audioSec);
  clearRetryCountdown();
  setAnalyzing(
    true,
    "正在生成热身反馈…",
    ["聆听你的声音节奏…", "生成热身评分与经验…"],
    estSec
  );
  const submitStartedAt = Date.now();
  try {
    const fd = new FormData();
    fd.append("audio", blobOrFile, filename);
    fd.append("warmup_type", w.code);
    fd.append("payload_json", JSON.stringify(w));
    fd.append("events_json", JSON.stringify(events));
    if (acousticsJson) fd.append("acoustics_json", acousticsJson);
    if (state.attemptId) fd.append("attempt_id", state.attemptId);
    const res = await apiPostForm("/api/warmup/analyze", fd);
    finishWarmupAnalysis(res, estSec);
  } catch (e) {
    if (e.status === 401 || e.isAuthExpired) {
      setAnalyzing(false);
      return;
    }
    const elapsedMs = Date.now() - submitStartedAt;
    const isBackendTimeout = e.status === 504 && /本次分析超时/.test(e.message || "");
    const shouldRecover =
      isRetryableAnalyzeError(e) &&
      state.attemptId &&
      e.status !== 429 &&
      !isBackendTimeout &&
      (elapsedMs >= 25000 || e.code === "ANALYSIS_RUNNING");
    if (shouldRecover) {
      const recovered = await recoverAnalyzedResult("warmup");
      if (recovered === ANALYSIS_RECOVERY_AUTH_EXPIRED) return;
      if (recovered) {
        finishWarmupAnalysis(recovered, estSec);
        return;
      }
    }
    setAnalyzing(false);
    if (isRetryableAnalyzeError(e)) {
      // 429 / 504 / network drop: keep the recorded WAV alive in memory and reuse the same attempt.
      const next = makePendingSubmit(blobOrFile, filename, audioSec, e, elapsedMs);
      next.events = events;
      next.acousticsJson = acousticsJson;
      state.warmupPendingSubmit = next;
      renderWarmup();
      const toastMsg =
        e.status === 429
          ? "当前排队较多，已保留录音，点击重试"
          : e.status === 504
            ? "分析超时，已保留录音，点击重试"
            : "连接中断，已保留录音，点击重试";
      showToast(toastMsg, 3600);
      return;
    }
    if (e.status === 409) {
      // Attempt expired / already claimed / warmup required: tell the user and restart from home.
      state.warmupPendingSubmit = null;
      state.attemptId = null;
      state.attemptExpiresAt = null;
      showToast(e.message || "本次练习已失效，请重新开始", 4200);
      await loadBootstrap().catch(() => {});
      switchTab("home");
      return;
    }
    state.warmupPendingSubmit = null;
    showToast(`热身分析失败：${e.message}`);
    renderWarmup();
  }
}

/* ==========================================================================
   03 · CORE PRACTICE VIEW (90 秒即兴实战 — 纯串行聚焦)
   ========================================================================== */

function renderPractice() {
  const pr = state.activeCombo.practice;
  const pMeta = modeUi(pr.code, pr.name);
  const pending = state.practicePendingSubmit;
  state.elapsedSec = 0;
  state.twistTriggered = false;
  state.twistEventMs = null;
  state.interruptTriggered = false;
  state.interruptEndMs = null;
  state.pausedForInterrupt = false;

  const isM10 = pr.code === "M10";
  const isM19 = pr.code === "M19";

  $root.innerHTML = `
    <header class="lesson-bar">
      <button id="btn-p-back" class="icon-btn" type="button" aria-label="返回">${icon("arrowLeft", 21)}</button>
      <div class="lesson-progress-track" aria-label="练习进度 2/3">
        <div class="lesson-progress-fill" style="width:66%;"></div>
      </div>
      <span id="p-timer" class="lesson-status tabular">${icon("clock", 16)} 01:30</span>
    </header>

    <section class="stack-sm">
      <div class="inline-kicker">
        ${icon(pMeta.icon, 16)} ${escapeHtml(pMeta.name)}${pr.framework ? ` · ${escapeHtml(pr.framework)}` : ""}
      </div>
      <h2 class="prompt-title">${escapeHtml(pr.title)}</h2>
      <p class="secondary" style="margin:0;">${escapeHtml(pr.prompt)}</p>

      <div class="roadsign-grid" id="p-roadsigns">
        ${(pr.roadsigns || [])
          .map(
            (r, idx) => `
          <div class="roadsign ${idx === 0 ? "active" : ""}" data-ridx="${idx}">
            <strong>${escapeHtml(r.label)}</strong>
            <span>${escapeHtml(r.hint)}</span>
          </div>
        `
          )
          .join("")}
      </div>
    </section>

    ${
      pending
        ? retryCardHtml("practice", pending)
        : `
    ${renderMicPermissionCard()}

    <!-- Dynamic Intervention Banner (M10 / M19) -->
    <section id="p-dynamic-banner" class="alert-card is-gold hidden"></section>

    <section class="mic-stage">
      <button id="btn-mic-orb" class="mic-orb-btn" type="button" aria-label="开始或停止录音">
        <span id="mic-orb-ring" class="mic-orb-ring"></span>
        <span id="mic-orb-core" class="mic-orb-core">${icon("mic", 26)}</span>
      </button>
      <div id="p-status-title" class="mic-status-title">
        点击麦克风开始即兴表达
      </div>
      <p id="p-status-sub" class="muted" style="margin:0;">
        自然开口即可，避免开场“不好意思 / 没准备好”
      </p>

      ${
        isM10 || isM19
          ? `<button id="btn-trigger-event" class="btn-ghost hidden" type="button" style="margin-top:4px;">
              ${icon("bolt", 15)} 立即触发${isM10 ? "突发词" : "打断插话"}
            </button>`
          : ""
      }
    </section>

    <div class="stage-footer">
      <button id="btn-p-primary" class="btn-primary" type="button">
        ${icon("mic", 18)} 开始 90 秒实战
      </button>
    </div>`
    }
  `;

  document.getElementById("btn-p-back").onclick = () => switchTab(state.tab);

  if (pending) {
    bindRetryCard("practice");
    return;
  }

  const toggleRecording = async () => {
    if (!state.recording) {
      try {
        await beginPracticeRecording(pr);
      } catch (e) {
        handleRecordingError(e);
      }
    } else {
      await finishPracticeRecording();
    }
  };

  document.getElementById("btn-mic-orb").onclick = toggleRecording;
  document.getElementById("btn-p-primary").onclick = toggleRecording;
  bindMicRetryButton(toggleRecording);

  const triggerBtn = document.getElementById("btn-trigger-event");
  if (triggerBtn) {
    triggerBtn.onclick = () => {
      if (isM10 && !state.twistTriggered) fireM10Twist(pr);
      if (isM19 && !state.interruptTriggered) fireM19Interrupt(pr);
    };
  }
}

async function beginPracticeRecording(pr) {
  const timerEl = document.getElementById("p-timer");
  const titleEl = document.getElementById("p-status-title");
  const subEl = document.getElementById("p-status-sub");
  const primaryBtn = document.getElementById("btn-p-primary");
  const orbRing = document.getElementById("mic-orb-ring");
  const orbCore = document.getElementById("mic-orb-core");
  const triggerBtn = document.getElementById("btn-trigger-event");

  state.elapsedSec = 0;

  await startMicCapture((vol) => {
    if (orbRing && !state.pausedForInterrupt) {
      const scale = 1 + Math.min(0.45, vol * 1.4);
      orbRing.style.transform = `scale(${scale.toFixed(2)})`;
    }
  });

  if (orbCore) orbCore.innerHTML = icon("stop", 22);
  if (titleEl) titleEl.textContent = "正在录音 · 直接切入主题";
  if (subEl) subEl.textContent = "已录制 0 秒 · 满 5 秒后可随时完成";
  if (primaryBtn) primaryBtn.innerHTML = `${icon("check", 18)} 完成并查看反馈`;
  if (triggerBtn) triggerBtn.classList.remove("hidden");
  emitAppEvent("recording:start", { stage: "practice", code: pr.code });

  state.timerId = setInterval(async () => {
    if (state.pausedForInterrupt) return;
    state.elapsedSec += 1;
    const left = Math.max(0, 90 - state.elapsedSec);
    if (timerEl) timerEl.innerHTML = `${icon("clock", 16)} ${formatMMSS(left)}`;
    if (subEl) subEl.textContent = `已录制 ${state.elapsedSec} 秒 · 句尾吐气停顿更有力量`;
    emitAppEvent("recording:tick", { stage: "practice", elapsedSec: state.elapsedSec, leftSec: left });

    const activeIdx = state.elapsedSec < 25 ? 0 : state.elapsedSec < 65 ? 1 : 2;
    document.querySelectorAll("#p-roadsigns .roadsign").forEach((el, i) => {
      el.classList.toggle("active", i === activeIdx);
      el.classList.toggle("done", i < activeIdx);
    });

    if (pr.code === "M10" && !state.twistTriggered && state.elapsedSec >= (pr.inject_at_sec || 35)) {
      fireM10Twist(pr);
    }
    if (pr.code === "M19" && !state.interruptTriggered && state.elapsedSec >= (pr.interrupt_at_sec || 32)) {
      fireM19Interrupt(pr);
    }

    if (left <= 0) {
      await finishPracticeRecording();
    }
  }, 1000);
}

function fireM10Twist(pr) {
  state.twistTriggered = true;
  state.twistEventMs = Date.now() - state.recStartMs;
  const banner = document.getElementById("p-dynamic-banner");
  if (!banner) return;
  banner.classList.remove("hidden");
  banner.innerHTML = `
    <div class="alert-card-head">
      ${icon("boltFill", 15)} 突发词空降 · 请在 10 秒内自然融入
    </div>
    <div style="font-size:18px;font-weight:800;color:var(--ink);">
      【${escapeHtml(pr.inject_word || "咖啡杯")}】
    </div>
    <div class="secondary" style="font-size:12.5px;">
      用比喻或具体例子把“${escapeHtml(pr.inject_word || "咖啡杯")}”编进你的观点里
    </div>
  `;
  if (navigator.vibrate) navigator.vibrate([100, 60, 100]);
  const triggerBtn = document.getElementById("btn-trigger-event");
  if (triggerBtn) triggerBtn.classList.add("hidden");
  emitAppEvent("event:m10", { word: pr.inject_word, eventMs: state.twistEventMs });
}

function fireM19Interrupt(pr) {
  state.interruptTriggered = true;
  state.pausedForInterrupt = true;
  const banner = document.getElementById("p-dynamic-banner");
  const orbBtn = document.getElementById("btn-mic-orb");
  const titleEl = document.getElementById("p-status-title");
  const triggerBtn = document.getElementById("btn-trigger-event");
  if (triggerBtn) triggerBtn.classList.add("hidden");

  if (state.stream) state.stream.getAudioTracks().forEach((t) => (t.enabled = false));
  if (orbBtn) orbBtn.classList.add("paused");
  if (titleEl) titleEl.textContent = "对方正在插话，请听完后复述控场…";

  const text = pr.interrupt_text || "等一下，我打断一下，你说的这个方案预算和排期怎么解决？";
  if (banner) {
    banner.classList.remove("hidden");
    banner.innerHTML = `
      <div class="alert-card-head">
        ${icon("messageAlert", 15)} ${escapeHtml(pr.interrupt_speaker || "评审提问")} 突然插话
      </div>
      <div style="font-size:14.5px;font-weight:800;line-height:1.45;color:var(--ink);">
        “${escapeHtml(text)}”
      </div>
      <div class="muted">接招策略：先肯定 → 提炼复述 → 拉回主线</div>
    `;
  }

  const resumeRecording = () => {
    if (!state.pausedForInterrupt) return;
    state.pausedForInterrupt = false;
    state.interruptEndMs = Date.now() - state.recStartMs;
    if (state.stream) state.stream.getAudioTracks().forEach((t) => (t.enabled = true));
    if (orbBtn) orbBtn.classList.remove("paused");
    if (titleEl) titleEl.textContent = "麦克风已恢复 · 用「肯定 + 复述」接住它";
    emitAppEvent("event:m19", { phase: "resumed", interruptEndMs: state.interruptEndMs });
  };
  emitAppEvent("event:m19", { phase: "triggered", text });

  if (window.speechSynthesis) {
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    const isEnglish = !/[\u4e00-\u9fff]/.test(text);
    utter.lang = isEnglish ? "en-US" : "zh-CN";
    utter.rate = isEnglish ? 1.0 : 1.08;
    utter.onend = resumeRecording;
    utter.onerror = resumeRecording;
    window.speechSynthesis.speak(utter);
    setTimeout(resumeRecording, 6500);
  } else {
    setTimeout(resumeRecording, 3500);
  }
}

async function finishPracticeRecording() {
  const audioSec = Math.max(5, state.elapsedSec);
  const blob = await stopMicCapture();
  if (!blob || blob.size < 1000) {
    showToast("录音内容过短，请至少发言 5 秒后再提交。");
    renderPractice();
    return;
  }
  await submitPracticeAudio(blob, blob.type === "audio/mpeg" ? "practice.mp3" : "practice.wav", audioSec);
}

async function submitPracticeAudio(blobOrFile, filename, audioSec = 30) {
  if (!state.activeCombo || !state.activeCombo.practice) return;
  const pr = state.activeCombo.practice;
  const existingPending = state.practicePendingSubmit;
  // Capture events, warmup metrics & client acoustics once so a retry sends the exact same payload.
  const events = existingPending && existingPending.events
    ? existingPending.events
    : { inject_at_ms: state.twistEventMs, interrupt_end_ms: state.interruptEndMs };
  const acousticsJson =
    existingPending && existingPending.acousticsJson !== undefined
      ? existingPending.acousticsJson
      : state.lastAcousticsJson || null;
  if (!existingPending) state.lastAcousticsJson = null;
  const warmupType =
    existingPending && existingPending.warmupType !== undefined
      ? existingPending.warmupType
      : state.warmupResult
        ? state.warmupResult.warmup_type
        : null;
  const warmupMetricsJson =
    existingPending && existingPending.warmupMetricsJson !== undefined
      ? existingPending.warmupMetricsJson
      : state.warmupResult
        ? JSON.stringify(state.warmupResult.metrics || {})
        : null;
  const estSec = estimateWaitSeconds("practice", audioSec);
  clearRetryCountdown();
  setAnalyzing(
    true,
    "正在为你整理表达反馈…",
    [
      "捕捉语速与停顿节奏…",
      "梳理表达结构与亮点…",
      "为你剪出高光与优化片段…",
    ],
    estSec
  );
  const submitStartedAt = Date.now();
  try {
    const fd = new FormData();
    fd.append("audio", blobOrFile, filename);
    fd.append("practice_type", pr.code);
    fd.append("payload_json", JSON.stringify(pr));
    fd.append("events_json", JSON.stringify(events));
    if (acousticsJson) fd.append("acoustics_json", acousticsJson);
    if (state.attemptId) fd.append("attempt_id", state.attemptId);
    if (warmupType && warmupMetricsJson !== null) {
      fd.append("warmup_type", warmupType);
      fd.append("warmup_metrics_json", warmupMetricsJson);
    }

    const res = await apiPostForm("/api/practice/analyze", fd);
    finishPracticeAnalysis(res, estSec);
  } catch (e) {
    if (e.status === 401 || e.isAuthExpired) {
      setAnalyzing(false);
      return;
    }
    const elapsedMs = Date.now() - submitStartedAt;
    const isBackendTimeout = e.status === 504 && /本次分析超时/.test(e.message || "");
    const shouldRecover =
      isRetryableAnalyzeError(e) &&
      state.attemptId &&
      e.status !== 429 &&
      !isBackendTimeout &&
      (elapsedMs >= 25000 || e.code === "ANALYSIS_RUNNING");
    if (shouldRecover) {
      const recovered = await recoverAnalyzedResult("practice");
      if (recovered === ANALYSIS_RECOVERY_AUTH_EXPIRED) return;
      if (recovered) {
        finishPracticeAnalysis(recovered, estSec);
        return;
      }
    }
    setAnalyzing(false);
    if (isRetryableAnalyzeError(e)) {
      // 429 / 504 / network drop: keep the recorded WAV and retry with the same attempt_id.
      const next = makePendingSubmit(blobOrFile, filename, audioSec, e, elapsedMs);
      next.events = events;
      next.acousticsJson = acousticsJson;
      next.warmupType = warmupType;
      next.warmupMetricsJson = warmupMetricsJson;
      state.practicePendingSubmit = next;
      renderPractice();
      const toastMsg =
        e.status === 429
          ? "当前排队较多，已保留录音，点击重试"
          : e.status === 504
            ? "分析超时，已保留录音，点击重试"
            : "连接中断，已保留录音，点击重试";
      showToast(toastMsg, 3600);
      return;
    }
    if (e.status === 409) {
      // Attempt expired / already claimed / warmup required: inform and allow a fresh start.
      state.practicePendingSubmit = null;
      state.attemptId = null;
      state.attemptExpiresAt = null;
      showToast(e.message || "本次练习已失效，请重新开始", 4200);
      await loadBootstrap().catch(() => {});
      switchTab("home");
      return;
    }
    state.practicePendingSubmit = null;
    showToast(`分析失败：${e.message}`, 4000);
    renderPractice();
  }
}

/* ==========================================================================
   04 · FEEDBACK + 20s MICRO-REFLECTION VIEW
   ========================================================================== */

function renderFeedback() {
  const d = state.feedbackData;
  if (!d) return switchTab("home");
  const fb = d.ai_feedback || {};
  const sc = fb.scores || {};
  const ac = d.acoustic_summary || {};
  const alert = fb.pre_apology_alert || {};
  const struct = fb.structure_check || {};
  const special = fb.special_mode_check || {};
  const hi = (fb.clips && fb.clips.highlight) || {};
  const imp = (fb.clips && fb.clips.improve) || {};
  const omniDiag = ac.omni_vocal_diag || {};
  const xp = d.xp_gains || {};

  const pitchLabelMap = {
    balanced: "语调有起伏",
    flat: "语调偏平直",
    high_tense: "开场音高偏紧",
    unknown: "平稳",
  };
  const pitchTxt = omniDiag.pitch_impression || pitchLabelMap[ac.pitch_variation_level] || "自然";

  const goodOptions = ["切题干脆", "语速稳健", "句尾停顿自然", "接招从容", "有具体故事"];
  const focusOptions = ["戒除开场道歉", "减少“那个/然后”", "结论先行", "结尾给行动请求", "放慢语速沉下来"];

  const fluencyScore = sc.fluency ?? 75;
  const structureScore = sc.structure ?? 75;
  const presenceScore = sc.presence ?? 80;
  const vocalScore = sc.vocal_energy ?? 78;

  $root.innerHTML = `
    <header class="lesson-bar">
      <button id="btn-fb-top-home" class="icon-btn" type="button" aria-label="返回首页">${icon("arrowLeft", 21)}</button>
      <div class="lesson-progress-track" aria-label="练习进度 3/3">
        <div class="lesson-progress-fill" style="width:100%;"></div>
      </div>
      <span class="lesson-status">${icon("check", 16)} 完成</span>
    </header>

    <div>
      <h1 class="page-title">表达反馈</h1>
      <p class="page-sub">先听高光切片，再攻克 1 个优化点</p>
    </div>

    ${
      ac.asr_quality_warning
        ? `
      <section class="alert-card is-gold" role="status">
        <div class="alert-card-head">
          ${icon("alertTriangle", 16)} 本次语音转写可能不够完整
        </div>
        <div style="font-size:13px;line-height:1.5;color:var(--ink);">
          检测到有效发声较长但识别到的文字偏少，评分与切片仅供参考，建议重新录制或在安静环境下再试一次。
        </div>
      </section>
    `
        : ""
    }

    ${
      alert.triggered
        ? `
      <section class="alert-card is-danger" role="alert">
        <div class="alert-card-head">
          ${icon("alertTriangle", 16)} 气场红牌 · 检测到开场「预先道歉」
        </div>
        <div style="font-size:13.5px;line-height:1.55;color:var(--ink);">
          ${alert.phrase ? `命中原话：<strong>“${escapeHtml(alert.phrase)}”</strong>。` : ""}
          ${escapeHtml(alert.feedback || "开场预先道歉会引导听众放大失误，建议直接用结论开局。")}
        </div>
      </section>
    `
        : ""
    }

    <!-- 2x2 Four-Dimension Dashboard -->
    <section class="metrics-grid">
      <div class="metric-tile">
        <div class="metric-head">
          <span class="m-label">${icon("wind", 14)} 流畅度</span>
          <span class="m-val tabular">${fluencyScore}</span>
        </div>
        <div class="mini-bar"><div class="mini-bar-fill" style="width:${fluencyScore}%;"></div></div>
        <span class="m-sub tabular">
          填充词 ${ac.filler_words_count ?? 0} 次 · 停顿 ${ac.valid_pause_count ?? 0} 处
        </span>
      </div>
      <div class="metric-tile">
        <div class="metric-head">
          <span class="m-label">${icon("layers", 14)} 结构分</span>
          <span class="m-val tabular">${structureScore}</span>
        </div>
        <div class="mini-bar"><div class="mini-bar-fill" style="width:${structureScore}%;"></div></div>
        <span class="m-sub">
          ${struct.bluf_first_10s ? "前 10s 直接切题" : "前 10s 略偏铺垫"}
        </span>
      </div>
      <div class="metric-tile ${alert.triggered ? "is-danger" : ""}">
        <div class="metric-head">
          <span class="m-label">${icon("shield", 14)} 气场稳健</span>
          <span class="m-val tabular">${presenceScore}</span>
        </div>
        <div class="mini-bar"><div class="mini-bar-fill" style="width:${presenceScore}%;"></div></div>
        <span class="m-sub">
          ${alert.triggered ? "触发预先道歉红牌" : "零预先道歉"}
        </span>
      </div>
      <div class="metric-tile">
        <div class="metric-head">
          <span class="m-label">${icon("activity", 14)} 声音活力</span>
          <span class="m-val tabular">${vocalScore}</span>
        </div>
        <div class="mini-bar"><div class="mini-bar-fill" style="width:${vocalScore}%;"></div></div>
        <span class="m-sub tabular">
          ${ac.speech_rate_cpm || 0} ${escapeHtml(ac.speech_rate_unit || "字/分")} · ${escapeHtml(pitchTxt)}
        </span>
      </div>
    </section>

    <!-- Overall & XP Gains (open canvas) -->
    <section class="stack-sm">
      <p class="summary-lead">
        ${icon("bulb", 18)}
        <span>${escapeHtml(fb.overall_summary || "完成本次即兴输出！")}</span>
      </p>
      ${
        omniDiag.sincerity_note
          ? `<p class="secondary" style="margin:0;">声音表现：${escapeHtml(omniDiag.sincerity_note)}</p>`
          : ""
      }
      ${
        special.note
          ? `<p class="secondary" style="margin:0;">场景观察：${escapeHtml(special.note)}</p>`
          : ""
      }
      <div class="xp-inline-row tabular">
        <span class="xp-inline-item"><strong>+${xp.agility || 0}</strong> 敏捷</span>
        <span class="xp-inline-item"><strong>+${xp.structure || 0}</strong> 结构</span>
        <span class="xp-inline-item"><strong>+${xp.composure || 0}</strong> 控场</span>
      </div>
    </section>

    <hr class="section-divider" />

    <!-- Audio Slices -->
    <section class="section-block">
      <h3 class="section-kicker">声文切片</h3>

      <article class="surface-card is-accent">
        <div class="row-between">
          <span class="inline-kicker">${icon("sparklesFill", 15)} 高光切片 · 必听</span>
          <span class="muted tabular">${formatMMSS((hi.start_ms || 0) / 1000)} – ${formatMMSS((hi.end_ms || 0) / 1000)} (${hi.duration_s || 0}s)</span>
        </div>
        ${
          d.highlight_clip_url
            ? `<audio class="slice-audio" controls preload="metadata" src="${d.highlight_clip_url}"></audio>`
            : `<p class="muted" style="margin:10px 0 8px;">切片音频暂不可用</p>`
        }
        ${hi.text ? `<p style="margin:0 0 4px;font-size:13.5px;font-weight:700;color:var(--ink);">“${escapeHtml(hi.text)}”</p>` : ""}
        <p class="secondary" style="margin:0;">${escapeHtml(hi.reason || "这一段节奏稳健、表达清晰。")}</p>
      </article>

      <article class="surface-card">
        <div class="row-between">
          <span class="inline-kicker" style="color:var(--ink);">${icon("target", 15)} 唯一优化切片</span>
          <span class="muted tabular">${formatMMSS((imp.start_ms || 0) / 1000)} – ${formatMMSS((imp.end_ms || 0) / 1000)} (${imp.duration_s || 0}s)</span>
        </div>
        ${
          d.improve_clip_url
            ? `<audio class="slice-audio" controls preload="metadata" src="${d.improve_clip_url}"></audio>`
            : `<p class="muted" style="margin:10px 0 8px;">切片音频暂不可用</p>`
        }
        ${imp.text ? `<p style="margin:0 0 6px;font-size:13.5px;font-weight:700;color:var(--ink);">“${highlightFillers(imp.text)}”</p>` : ""}
        <p class="secondary" style="margin:0;">${escapeHtml(imp.issue || "建议减少冗余铺垫，直奔核心观点。")}</p>
        <div class="rewrite-box">
          <div class="row-between">
            <span class="muted" style="font-weight:700;color:var(--ink-2);">优化示范逐字稿（可大声跟读一遍）</span>
          </div>
          <p>“${escapeHtml(imp.rewrite_demo || "先说结论：项目目前进展顺利，接下来我们聚焦最核心的一步推进。")}”</p>
        </div>
      </article>

      <details class="transcript-details">
        <summary class="transcript-summary">
          <span class="transcript-summary-left">
            ${icon("transcript", 16)}
            <span>完整逐字记录（${(ac.filler_details || []).length ? `含填充词：${escapeHtml((ac.filler_details || []).join("、"))}` : "零填充词"}）</span>
          </span>
          ${icon("chevronDown", 16, "transcript-chevron")}
        </summary>
        <p class="transcript-body">
          ${highlightFillers(d.transcript || "（无文本）")}
        </p>
      </details>
    </section>

    <hr class="section-divider" />

    <!-- 20s Micro-Reflection (open canvas) -->
    <section class="section-block" id="reflect-card">
      <div>
        <h3 class="section-kicker">20 秒微自省</h3>
        <p class="muted" style="margin:4px 0 0;">点选或写 1 句话，自动归档至本周复盘</p>
      </div>

      <div class="reflect-label">今天做得最好的 1 点</div>
      <div class="chip-group" id="good-chips">
        ${goodOptions.map((t) => `<button type="button" class="chip" data-good="${t}">${t}</button>`).join("")}
      </div>
      <input id="input-good" class="text-input" placeholder="或输入自定义亮点…" value="${escapeHtml(state.selectedGood)}" />

      <div class="reflect-label" style="margin-top:8px;">明天想专注改进的 1 个维度</div>
      <div class="chip-group" id="focus-chips">
        ${focusOptions.map((t) => `<button type="button" class="chip" data-focus="${t}">${t}</button>`).join("")}
      </div>
      <input id="input-focus" class="text-input" placeholder="或输入明天专注点…" value="${escapeHtml(state.selectedFocus)}" />
    </section>

    <div class="stack-sm" style="margin-top:4px;">
      <button id="btn-save-reflect" class="btn-primary" type="button">
        ${icon("check", 18)} 保存自省 · 点亮今日
      </button>
      <button id="btn-back-home" class="btn-secondary" type="button">返回首页</button>
    </div>
  `;

  document.getElementById("btn-fb-top-home").onclick = async () => {
    await loadBootstrap();
    switchTab("home");
  };

  const inputGood = document.getElementById("input-good");
  const inputFocus = document.getElementById("input-focus");

  $root.querySelectorAll("[data-good]").forEach((btn) => {
    btn.onclick = () => {
      $root.querySelectorAll("[data-good]").forEach((x) => x.classList.remove("selected-good"));
      btn.classList.add("selected-good");
      inputGood.value = btn.dataset.good;
    };
  });
  $root.querySelectorAll("[data-focus]").forEach((btn) => {
    btn.onclick = () => {
      $root.querySelectorAll("[data-focus]").forEach((x) => x.classList.remove("selected-focus"));
      btn.classList.add("selected-focus");
      inputFocus.value = btn.dataset.focus;
    };
  });

  document.getElementById("btn-save-reflect").onclick = async () => {
    const good = inputGood.value.trim() || "顺利完成了今天的 3 分钟开口闭环";
    const focus = inputFocus.value.trim() || "句尾停顿吸气，减少填充词";
    try {
      const res = await apiPostJson(`/api/sessions/${d.session_id}/reflect`, {
        reflection_good: good,
        reflection_next_focus: focus,
      });
      if (state.bootstrap) {
        if (res.profile) state.bootstrap.profile = res.profile;
        if (res.achievements) state.bootstrap.achievements = res.achievements;
      }
      emitAppEvent("reflect:saved", { result: res });
      showLoopXpModal(
        res,
        d.xp_gains,
        res.newly_unlocked_achievements || [],
        state.lastPracticeAmethystReward
      );
      state.lastPracticeAmethystReward = null;
    } catch (e) {
      showToast(`保存失败：${e.message}`);
    }
  };

  document.getElementById("btn-back-home").onclick = async () => {
    await loadBootstrap();
    switchTab("home");
  };
}

/* ==========================================================================
   05 · WEEKLY REVIEW VIEW (周度 5 分钟成长对比卡)
   ========================================================================== */

function historyCategoryLabel(code, fallbackName = "即兴练习") {
  const m = modeUi(code, fallbackName);
  return m.category || m.shortName || fallbackName;
}

function historySummaryPhrase(session) {
  const rawAi = session && session.ai_feedback && session.ai_feedback.summary_title;
  const cleanedAi = String(rawAi || "")
    .replace(/[「」『』【】“”‘’"'《》（）()[\]]+/g, "")
    .trim();
  if (cleanedAi) return cleanedAi;

  const segs = Array.isArray(session && session.transcript_segments) ? session.transcript_segments : [];
  const rawTxt = segs
    .map((seg) => (seg && seg.text ? String(seg.text).trim() : ""))
    .filter(Boolean)
    .join("");
  if (rawTxt) {
    const stripped = rawTxt
      .replace(/^(不好意思|对不起|抱歉|我有点紧张|有点紧张|先说(?:核心)?结论|那个|其实|然后|就是说?|嗯+|呃+)[，。！？；：、,\s]*/g, "")
      .split(/[，。！？；\n,.!?;]/)[0]
      .trim();
    if (stripped.length >= 2) {
      return /[\u4e00-\u9fff]/.test(stripped) ? stripped.slice(0, 10) : stripped.split(/\s+/).slice(0, 3).join(" ");
    }
  }
  const fallbackTitle = String((session && session.prompt_payload && session.prompt_payload.title) || "即兴练习")
    .split("·")
    .pop()
    .replace(/^(盲盒词|随机词)[：:\s]*/i, "")
    .replace(/[「」『』【】“”‘’"'《》]+/g, "")
    .trim();
  if (!fallbackTitle) return "即兴练习";
  return /[\u4e00-\u9fff]/.test(fallbackTitle) ? fallbackTitle.slice(0, 10) : fallbackTitle;
}

function renderHistoryScoreDim(label, value) {
  const num = Number(value);
  const hasScore = value !== null && value !== undefined && value !== "" && Number.isFinite(num);
  if (!hasScore) {
    return `<span class="history-score-dim">${escapeHtml(label)} -</span>`;
  }
  const cls = num > 90 ? "history-score-dim is-high" : "history-score-dim";
  return `<span class="${cls}">${escapeHtml(label)} ${num}</span>`;
}

function renderWeekly() {
  const w = state.weekly;
  if (!w) return;

  const toLocalIso = (dt) =>
    `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
  const dayNames = ["一", "二", "三", "四", "五", "六", "日"];
  const startDt = new Date(w.week_start + "T00:00:00");
  const practicedSet = new Set(w.practiced_days || []);
  const todayStr = toLocalIso(new Date());

  const calendarHtml = dayNames
    .map((dn, idx) => {
      const d = new Date(startDt);
      d.setDate(startDt.getDate() + idx);
      const iso = toLocalIso(d);
      const done = practicedSet.has(iso);
      const isToday = iso === todayStr;
      return `
        <div class="day-col">
          <span>${dn}</span>
          <div class="day-dot ${done ? "done" : ""} ${isToday ? "today" : ""}">${done ? icon("check", 14) : "·"}</div>
        </div>
      `;
    })
    .join("");

  const heroHtml = (daysActive, subtitle) => `
    <header class="weekly-hero">
      <div class="weekly-hero-top">
        <div>
          <h1 class="page-title">本周复盘</h1>
          <p class="page-sub">${escapeHtml(subtitle)}</p>
        </div>
        <span class="weekly-hero-glyph" aria-hidden="true">${icon("trendChart", 40)}</span>
      </div>
      <div class="hero-inset-card">
        <div class="hero-inset-head">
          <span class="hero-inset-title">本周打卡</span>
          <span class="hero-inset-count tabular">${daysActive} / 7 天</span>
        </div>
        <div class="week-strip">${calendarHtml}</div>
      </div>
    </header>
  `;

  if (!w.session_count) {
    $root.innerHTML = `
      ${heroHtml(0, "对比周初与周末切片，看见进步")}
      <section class="empty-state">
        <div class="empty-icon">${icon("mic", 26)}</div>
        <h3>还没有本周练习记录</h3>
        <p>${escapeHtml(w.ai_weekly_advice)}</p>
        <button id="btn-empty-start" class="btn-primary" type="button" style="max-width:280px;">
          去完成首次 3 分钟练习
        </button>
      </section>
    `;
    document.getElementById("btn-empty-start").onclick = () => switchTab("home");
    return;
  }

  const sm = w.summary_metrics;
  const cmp = w.highlight_compare;
  const deltaText = (a, b) => {
    const diff = b - a;
    if (diff > 0) return `<span class="delta-tag is-up tabular">+${diff} ↑</span>`;
    if (diff < 0) return `<span class="delta-tag is-down tabular">${diff}</span>`;
    return `<span class="delta-tag">持平</span>`;
  };

  const earlyUi = modeUi(cmp.early.practice_type, cmp.early.practice_type);
  const latestUi = modeUi(cmp.latest.practice_type, cmp.latest.practice_type);
  const achievements = w.achievements || [];
  const unlockedCount = achievements.filter((a) => a.unlocked).length;

  $root.innerHTML = `
    ${heroHtml(sm.days_active, "对比周初与最新高光片段")}

    <section class="section-block">
      <div class="row-between">
        <h3 class="section-kicker">本周表达变化</h3>
        <span class="muted tabular">共 ${sm.session_count} 场</span>
      </div>
      <div class="delta-list">
        <div class="delta-row">
          <span class="delta-label">${icon("wind", 17)} 流畅度</span>
          <span class="delta-value tabular">${sm.fluency.start} → ${sm.fluency.end} ${deltaText(sm.fluency.start, sm.fluency.end)}</span>
        </div>
        <div class="delta-row">
          <span class="delta-label">${icon("layers", 17)} 结构分</span>
          <span class="delta-value tabular">${sm.structure.start} → ${sm.structure.end} ${deltaText(sm.structure.start, sm.structure.end)}</span>
        </div>
        <div class="delta-row">
          <span class="delta-label">${icon("activity", 17)} 声音活力</span>
          <span class="delta-value tabular">${sm.vocal_energy.start} → ${sm.vocal_energy.end} ${deltaText(sm.vocal_energy.start, sm.vocal_energy.end)}</span>
        </div>
        <div class="delta-row">
          <span class="delta-label">${icon("shield", 17)} 零预先道歉</span>
          <span class="delta-tag is-accent tabular">${sm.zero_pre_apology_sessions} / ${sm.session_count} 场</span>
        </div>
      </div>
    </section>

    <hr class="section-divider" />

    <section class="section-block">
      <h3 class="section-kicker">高光片段对比</h3>
      <div class="surface-soft">
        <div class="row-between">
          <span style="font-size:13px;font-weight:700;color:var(--ink-2);">周初 · ${escapeHtml(earlyUi.name)}</span>
          <span class="muted tabular">${cmp.early.date}</span>
        </div>
        ${
          cmp.early.clip_url
            ? `<audio class="slice-audio" controls preload="metadata" src="${cmp.early.clip_url}" style="margin-bottom:0;"></audio>`
            : `<p class="muted" style="margin:8px 0 0;">无切片音频</p>`
        }
      </div>
      <div class="surface-card is-accent" style="padding:14px 16px;">
        <div class="row-between">
          <span class="inline-kicker">最新 · ${escapeHtml(latestUi.name)}</span>
          <span class="muted tabular">${cmp.latest.date}</span>
        </div>
        ${
          cmp.latest.clip_url
            ? `<audio class="slice-audio" controls preload="metadata" src="${cmp.latest.clip_url}" style="margin-bottom:0;"></audio>`
            : `<p class="muted" style="margin:8px 0 0;">无切片音频</p>`
        }
      </div>
    </section>

    <hr class="section-divider" />

    <section class="section-block">
      <div class="row-between">
        <h3 class="section-kicker">下周练习建议</h3>
        <button id="btn-refresh-weekly" class="text-action" type="button">
          ${icon("refresh", 14)} 更新
        </button>
      </div>
      <div class="surface-soft is-accent">
        <p class="summary-lead" style="font-size:13.5px;font-weight:600;">
          ${icon("sparklesFill", 16)}
          <span>${escapeHtml(w.ai_weekly_advice)}</span>
        </p>
      </div>
    </section>

    <hr class="section-divider" />

    <section class="section-block">
      <div class="row-between">
        <h3 class="section-kicker">里程碑徽章</h3>
        <button id="btn-weekly-ach-tree" class="text-action tabular" type="button">
          已解锁 ${unlockedCount} / ${achievements.length} ${icon("chevronRight", 14)}
        </button>
      </div>
      <div class="medal-grid">
        ${sortAchievementsForSummary(achievements)
          .slice(0, 6)
          .map(
            (a) => `
          <button class="medal-item ${a.unlocked ? "unlocked" : ""}" type="button" data-weekly-ach="${escapeHtml(a.key)}" data-weekly-branch="${escapeHtml(a.branch || "all")}" title="${escapeHtml(a.desc)}">
            ${renderAchievementBadge(a, { size: 74 })}
            <strong class="medal-title">${escapeHtml(a.title)}</strong>
            <span class="medal-desc tabular">${escapeHtml(formatAchProgress(a))}</span>
          </button>
        `
          )
          .join("")}
      </div>
    </section>

    <hr class="section-divider" />

    <section class="section-block">
      <h3 class="section-kicker">历史练习与微自省</h3>
      <div class="history-list">
        ${(w.recent_sessions || [])
          .map((s) => {
            const sc = (s.ai_feedback && s.ai_feedback.scores) || {};
            const m = modeUi(s.practice_type, "即兴练习");
            const category = historyCategoryLabel(s.practice_type, "即兴练习");
            const summaryPhrase = historySummaryPhrase(s);
            const fullTitle = `${category} · ${summaryPhrase}`;
            return `
            <div class="history-row">
              <span class="history-avatar">${icon(m.icon, 17)}</span>
              <div class="history-body">
                <div class="history-title" title="${escapeHtml(fullTitle)}">${escapeHtml(fullTitle)}</div>
                <div class="history-scores tabular">
                  ${renderHistoryScoreDim("流畅", sc.fluency)} · ${renderHistoryScoreDim("结构", sc.structure)} · ${renderHistoryScoreDim("气场", sc.presence)} · ${renderHistoryScoreDim("活力", sc.vocal_energy)}
                </div>
                ${
                  s.reflection_good || s.reflection_next_focus
                    ? `<div class="history-notes">
                        <div class="history-note-line"><span class="history-note-label">亮点：</span>${escapeHtml(s.reflection_good || "-")}</div>
                        <div class="history-note-line"><span class="history-note-label">下次：</span>${escapeHtml(s.reflection_next_focus || "-")}</div>
                      </div>`
                    : ""
                }
              </div>
              <span class="history-date tabular">${s.session_date}</span>
            </div>
          `;
          })
          .join("")}
      </div>
    </section>
  `;

  const refBtn = document.getElementById("btn-refresh-weekly");
  if (refBtn) {
    refBtn.onclick = async () => {
      refBtn.textContent = "更新中…";
      state.weekly = await apiGet("/api/weekly-report?refresh=true");
      renderWeekly();
      showToast("周度建议已更新");
    };
  }

  const wkTreeBtn = document.getElementById("btn-weekly-ach-tree");
  if (wkTreeBtn) {
    wkTreeBtn.onclick = () => openAchievementTreeSheet("all");
  }
  $root.querySelectorAll("[data-weekly-ach]").forEach((btn) => {
    btn.onclick = () => openAchievementTreeSheet(btn.dataset.weeklyBranch || "all", btn.dataset.weeklyAch);
  });
}

/* ==========================================================================
   06 · MINE VIEW (我的 — 紫水晶余额、道具横向滑块、成就横向滑块)
   ========================================================================== */

function bindHorizontalScroll(rootEl) {
  if (!rootEl) return;
  rootEl.querySelectorAll(".h-scroll-row").forEach((row) => {
    let dragging = false;
    let dragged = false;
    let startX = 0;
    let startScrollLeft = 0;
    let suppressClickUntil = 0;

    // 1. Desktop mouse click-and-drag horizontal swipe (native touch stays untouched)
    const onMouseMove = (e) => {
      if (!dragging) return;
      const dx = e.clientX - startX;
      if (!dragged && Math.abs(dx) > 5) {
        dragged = true;
        row.classList.add("is-dragging");
      }
      if (dragged) {
        row.scrollLeft = startScrollLeft - dx;
        e.preventDefault();
      }
    };

    const endDrag = () => {
      if (!dragging) return;
      dragging = false;
      row.classList.remove("is-dragging");
      if (dragged) {
        suppressClickUntil = Date.now() + 200;
      }
      dragged = false;
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", endDrag);
    };

    row.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || row.scrollWidth <= row.clientWidth) return;
      dragging = true;
      dragged = false;
      startX = e.clientX;
      startScrollLeft = row.scrollLeft;
      window.addEventListener("mousemove", onMouseMove);
      window.addEventListener("mouseup", endDrag);
    });

    // Swallow accidental click immediately after a horizontal drag gesture
    row.addEventListener(
      "click",
      (e) => {
        if (Date.now() < suppressClickUntil) {
          e.preventDefault();
          e.stopPropagation();
        }
      },
      true
    );

    // 2. Boundary-aware vertical wheel -> horizontal scroll on desktop
    row.addEventListener(
      "wheel",
      (e) => {
        const maxScroll = row.scrollWidth - row.clientWidth;
        if (maxScroll <= 1) return;
        if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
          const goingRight = e.deltaY > 0 && row.scrollLeft < maxScroll - 1;
          const goingLeft = e.deltaY < 0 && row.scrollLeft > 1;
          if (goingRight || goingLeft) {
            row.scrollLeft += e.deltaY;
            e.preventDefault();
          }
        }
      },
      { passive: false }
    );
  });
}

function renderAccountSectionHtml() {
  const account = state.account || {};
  const email = account.email || "";
  const username = account.username || "";
  const isAdmin = !!(state.isAdmin || account.role === "admin");
  const isSandbox = account.id === "test-sandbox-user";
  const hasAuth = !!(window.__iTALK_AUTH__ && typeof window.__iTALK_AUTH__.logout === "function");
  const displayEmail = isSandbox
    ? "本地测试沙盒"
    : email || (isAdmin ? "管理员账号" : "当前登录账号");
  const initial = (displayEmail || "我").trim().charAt(0).toUpperCase() || "我";
  const metaParts = [];
  if (isSandbox) metaParts.push("test-sandbox-user");
  if (username && username !== email && !isAdmin && !isSandbox) metaParts.push(`用户名 ${username}`);
  return `
    <section class="account-section" aria-label="账号">
      <h2 class="mine-section-title">账号</h2>
      <div class="account-card">
        <span class="account-avatar" aria-hidden="true">${escapeHtml(initial)}</span>
        <div class="account-info">
          <span class="account-email">${escapeHtml(displayEmail)}</span>
          <span class="account-meta">
            <span class="account-role-badge ${isAdmin ? "is-admin" : ""}">${isSandbox && isAdmin ? "本地管理员" : isAdmin ? "管理员" : isSandbox ? "本地沙盒" : "试用成员"}</span>
            ${metaParts.length ? `<span>${escapeHtml(metaParts.join(" · "))}</span>` : ""}
          </span>
        </div>
        ${
          isAdmin
            ? `<a class="account-admin-link" href="/admin" target="_blank" rel="noopener noreferrer">打开管理台 ${icon("chevronRight", 14)}</a>`
            : ""
        }
      </div>
      <button id="btn-account-logout" class="btn-ghost account-logout" type="button" ${hasAuth ? "" : "disabled"}>
        ${icon("logout", 17)} 退出登录
      </button>
      <p class="muted" style="margin:0;">${
        isSandbox
          ? isAdmin
            ? "本地免登录沙盒 + 本地沙盒管理员（ITALK_LOCAL_AUTO_LOGIN=1 / ITALK_LOCAL_SANDBOX_ADMIN=1），点击「打开管理台」直接进 /admin；退出后回 landing 并可点「进入本地沙盒」再进入。"
            : "当前为本地免登录沙盒（ITALK_LOCAL_AUTO_LOGIN=1），退出后回 landing 并可点「进入本地沙盒」再次进入。"
          : "退出后需要重新输入账号与手势；游客试玩记录与登录状态无关。"
      }</p>
    </section>`;
}

function renderMine() {
  const b = state.bootstrap;
  if (!b) return;
  const p = b.profile || {};
  const amethysts = Number(p.amethysts ?? 5);
  const energy = Number(p.energy ?? 5);
  const energyMax = Number(p.energy_max ?? 5);
  const shields = Number(p.streak_freeze_left ?? 1);
  const abilityScore = Number(p.ability_score ?? 1.0);
  const nextInt = Number(p.next_ability_int ?? Math.floor(abilityScore) + 1);
  const progressPct = Math.max(6, Math.round(Number(p.ability_progress ?? 0) * 100));
  const achievements = b.achievements || [];
  const sortedAchievements = sortAchievementsForSummary(achievements);
  const unlockedCount = achievements.filter((a) => a.unlocked).length;
  const appearancePref = getAppearancePref();
  const practiceLang = p.practice_language || "zh";

  $root.innerHTML = `
    <!-- Compact Ability Milestone Reward Banner -->
    <section class="mine-hero">
      <div class="mine-hero-copy">
        <span class="unit-banner-kicker">能力进阶奖励</span>
        <div class="mine-hero-main tabular">
          <span class="mine-hero-level">${abilityScore.toFixed(1)}<span class="mine-hero-arrow">→</span>${nextInt}.0</span>
          <span class="mine-hero-reward">+5 紫水晶</span>
        </div>
        <div class="mine-hero-bar" aria-label="距离下次紫水晶奖励进度">
          <div class="mine-hero-bar-fill" style="width:${progressPct}%;"></div>
        </div>
      </div>
      <div class="mine-hero-art" aria-hidden="true">
        ${cartoonAmethyst(56, true)}
      </div>
    </section>

    <!-- Items Horizontal Carousel (Icon + Name + Count only) -->
    <section class="section-block">
      <div class="row-between">
        <h2 class="mine-section-title">道具</h2>
        <span class="muted">点击兑换</span>
      </div>
      <div class="h-scroll-row" id="mine-items-row" role="list" aria-label="道具列表">
        <button class="item-card" type="button" data-item-key="streak_shield" role="listitem">
          <div class="item-card-art">${cartoonShield(64, true)}</div>
          <span class="item-card-name">免断签盾牌</span>
          <span class="item-card-count ${shields <= 0 ? "is-zero" : ""} tabular">x${shields}</span>
        </button>

        <button class="item-card" type="button" data-item-key="energy" role="listitem">
          <div class="item-card-art">${cartoonEnergy(64, { showcase: true, level: energy, max: energyMax })}</div>
          <span class="item-card-name">能量值</span>
          <span class="item-card-count ${energy <= 0 ? "is-zero" : ""} tabular">${energy}/${energyMax}</span>
        </button>

        <button class="item-card" type="button" data-item-key="amethyst" role="listitem">
          <div class="item-card-art">${cartoonAmethyst(64, true)}</div>
          <span class="item-card-name">紫水晶</span>
          <span class="item-card-count ${amethysts <= 0 ? "is-zero" : ""} tabular">x${amethysts}</span>
        </button>
      </div>
    </section>

    <hr class="section-divider" />

    <!-- Achievements Horizontal Carousel + Full 28-Node Tree Trigger -->
    <section class="section-block">
      <div class="row-between">
        <h2 class="mine-section-title">成就</h2>
        <button id="btn-mine-ach-tree" class="text-action tabular" type="button">
          已解锁 ${unlockedCount} / ${achievements.length} ${icon("chevronRight", 14)}
        </button>
      </div>
      <div class="h-scroll-row" id="mine-achievements-row" role="list" aria-label="成就列表">
        ${sortedAchievements
          .map(
            (a) => `
          <button class="ach-card ${a.unlocked ? "unlocked" : ""}" type="button" data-ach-key="${escapeHtml(a.key)}" data-ach-branch="${escapeHtml(a.branch || "all")}" role="listitem" title="${escapeHtml(a.desc)}">
            ${renderAchievementBadge(a, { size: 70 })}
            <strong class="medal-title">${escapeHtml(a.title)}</strong>
          </button>
        `
          )
          .join("")}
      </div>
    </section>

    <hr class="section-divider" />

    <!-- Account (User system v1): email / role / admin console / logout -->
    ${renderAccountSectionHtml()}

    <hr class="section-divider" />

    <!-- Settings (Appearance & Practice Language — Tiled Single-Select Buttons) -->
    <section class="section-block">
      <h2 class="mine-section-title">设置</h2>

      <div class="setting-group">
        <span class="setting-label">外观</span>
        <div class="setting-tile-group" role="radiogroup" aria-label="外观设置">
          ${[
            ["light", "浅色"],
            ["dark", "深色"],
            ["system", "系统"],
          ]
            .map(
              ([val, label]) => `
            <button
              class="setting-tile-btn ${appearancePref === val ? "is-active" : ""}"
              type="button"
              role="radio"
              aria-checked="${appearancePref === val ? "true" : "false"}"
              data-setting-appearance="${val}"
            >${label}</button>
          `
            )
            .join("")}
        </div>
      </div>

      <div class="setting-group">
        <span class="setting-label">练习语言</span>
        <div class="setting-tile-group" role="radiogroup" aria-label="练习语言设置">
          ${[
            ["zh", "中文"],
            ["random", "随机"],
            ["en", "英文"],
          ]
            .map(
              ([val, label]) => `
            <button
              class="setting-tile-btn ${practiceLang === val ? "is-active" : ""}"
              type="button"
              role="radio"
              aria-checked="${practiceLang === val ? "true" : "false"}"
              data-setting-lang="${val}"
            >${label}</button>
          `
            )
            .join("")}
        </div>
      </div>
    </section>
  `;

  $root.querySelectorAll("[data-item-key]").forEach((card) => {
    card.onclick = () => openItemPurchaseSheet(card.dataset.itemKey);
  });

  const treeBtn = document.getElementById("btn-mine-ach-tree");
  if (treeBtn) {
    treeBtn.onclick = () => openAchievementTreeSheet("all");
  }

  $root.querySelectorAll("[data-ach-key]").forEach((card) => {
    card.onclick = () => {
      openAchievementTreeSheet(card.dataset.achBranch || "all", card.dataset.achKey);
    };
  });

  $root.querySelectorAll("[data-setting-appearance]").forEach((btn) => {
    btn.onclick = () => {
      const nextPref = btn.dataset.settingAppearance;
      setAppearancePref(nextPref);
      renderMine();
    };
  });

  const langLabels = { zh: "中文", random: "随机", en: "英文" };
  $root.querySelectorAll("[data-setting-lang]").forEach((btn) => {
    btn.onclick = async () => {
      const nextLang = btn.dataset.settingLang;
      if (nextLang === practiceLang) return;
      $root.querySelectorAll("[data-setting-lang]").forEach((b) => (b.disabled = true));
      try {
        const res = await apiPostJson("/api/profile/settings", { practice_language: nextLang });
        if (state.bootstrap) {
          state.bootstrap.profile = res.profile;
          state.bootstrap.daily_combo = res.daily_combo;
          state.bootstrap.reroll_remaining = res.reroll_remaining;
        }
        state.activeCombo = {
          warmup: res.daily_combo.warmup,
          practice: res.daily_combo.practice,
        };
        state.warmupResult = null;
        renderMine();
        emitAppEvent("settings:updated", { result: res });
        showToast(`练习语言已切换为「${langLabels[nextLang] || nextLang}」`);
      } catch (e) {
        $root.querySelectorAll("[data-setting-lang]").forEach((b) => (b.disabled = false));
        showToast(e.message || "语言切换失败，请重试");
      }
    };
  });

  const logoutBtn = document.getElementById("btn-account-logout");
  if (logoutBtn) {
    logoutBtn.onclick = async () => {
      const auth = window.__iTALK_AUTH__;
      if (!auth || typeof auth.logout !== "function") {
        showToast("退出登录暂不可用，请刷新页面后重试");
        return;
      }
      if (logoutBtn.disabled) return;
      const ok = window.confirm("确定要退出登录吗？退出后需要重新输入账号和手势。");
      if (!ok) return;
      logoutBtn.disabled = true;
      logoutBtn.innerHTML = `${icon("refresh", 17)} 正在退出…`;
      try {
        await auth.logout();
        resetAppForAuthGate();
        window.scrollTo(0, 0);
      } catch (e) {
        logoutBtn.disabled = false;
        logoutBtn.innerHTML = `${icon("logout", 17)} 退出登录`;
        showToast(e.message || "退出登录失败，请重试");
      }
    };
  }

  bindHorizontalScroll($root);
}

/* ==========================================================================
   INIT
   ========================================================================== */

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

window.__iTALK_APP__ = {
  state,
  render,
  renderTopStatusBar,
  switchTab,
  openFlowView,
  loadBootstrap,
  abortActiveTimers,
  submitWarmupAudio,
  submitPracticeAudio,
  finishWarmupRecording,
  finishPracticeRecording,
  fireM10Twist,
  fireM19Interrupt,
  showWarmupRewardModal,
  showLoopXpModal,
  showAchievementModal,
  closeRewardModal,
  openItemPurchaseSheet,
  openAchievementTreeSheet,
  closePurchaseSheet,
  setAnalyzing,
  applyHostTheme,
  getAppearancePref,
  setAppearancePref,
  resampleToTargetRate,
  encodeWav16BitMono,
  startMicCapture,
  stopMicCapture,
  getMicErrorGuidance,
  renderMicPermissionCard,
  bindMicRetryButton,
  icon,
  formatMMSS,
  escapeHtml,
  modeUi,
  resetAppForAuthGate,
  showToast,
  setTipHidden,
  apiGet,
  apiPostJson,
  apiPostForm,
  onEvent(fn) {
    _appListeners.add(fn);
    return () => _appListeners.delete(fn);
  },
};

function setupMidnightEnergyWatcher() {
  const checkDateRollover = async () => {
    const nowIso = toLocalDateIso(new Date());
    if (state.lastKnownDate && nowIso !== state.lastKnownDate && !state.recording) {
      try {
        await loadBootstrap();
        render();
        showToast("已过 24:00，今日能量值已自动充满 5/5");
      } catch {}
    }
  };
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) checkDateRollover();
  });
  setInterval(checkDateRollover, 60000);
}

async function bootAfterAuth() {
  try {
    await loadBootstrap();
    state.lastKnownDate = toLocalDateIso(new Date());
    render();
    emitAppEvent("ready", { bootstrap: state.bootstrap });
  } catch (e) {
    if (e && (e.status === 401 || e.isAuthExpired)) return; // gate is already taking over
    $root.innerHTML = `<div class="empty-state"><h3>服务暂未连接</h3><p>${escapeHtml(e.message)}</p></div>`;
  }
}

(async function init() {
  syncThemeFromHost();
  setupMidnightEnergyWatcher();

  // Auth gate first: never hit /api/bootstrap or render app content without an active session.
  const auth = window.__iTALK_AUTH__;
  if (auth && typeof auth.ensureAuthenticated === "function") {
    let gateResult = null;
    try {
      gateResult = await auth.ensureAuthenticated();
    } catch {
      gateResult = null;
    }
    // Pending review / logged-out states keep the gate visible and never enter the app.
    if (!gateResult || gateResult.status !== "authenticated") return;
    const session = gateResult.session || {};
    state.account = session.account || null;
    state.isAdmin = !!(session.is_admin || (session.account && session.account.role === "admin"));
  }

  await bootAfterAuth();
})();
