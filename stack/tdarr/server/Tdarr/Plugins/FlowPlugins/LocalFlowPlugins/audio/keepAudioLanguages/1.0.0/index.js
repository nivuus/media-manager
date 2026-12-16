"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.plugin = exports.findOriginalLanguage = exports.planAudioLanguages = exports.languageName = exports.details = void 0;

// Keeps the audio tracks of the household languages (an input) and of the
// work's original language, and drops the rest; within a kept language it keeps
// the best main track. Accessory tracks (commentary, audio description) of a
// kept language are always kept; they are recognised by their disposition flags
// (flagAccessoryAudio runs first and flags the unflagged ones).
//
// The original language is the one Radarr (movies) or Sonarr (series) records,
// never a guess from track order. It is matched to the tracks through the ICU
// language names Node ships (Intl.DisplayNames), so any ISO 639 tag works
// (fre, fra, fr and fr-CA all read "French"). Nothing is removed when the work
// is unknown to Radarr/Sonarr or when no track carries its original language:
// in December 2026 that was 968 of 7,319 files, nearly all with untagged or
// mis-tagged tracks.
//
// As an ffmpegCommand builder it only marks streams removed; the work is done
// by the Execute step of the path it runs on.

const ARR = [
  { name: 'radarr', url: 'RADARR_URL', key: 'RADARR_API_KEY', path: '/api/v3/movie' },
  { name: 'sonarr', url: 'SONARR_URL', key: 'SONARR_API_KEY', path: '/api/v3/series' },
];

const details = () => ({
  name: 'Keep Audio Languages',
  description: 'Keeps the household languages and the original language (from Radarr/Sonarr); '
    + 'one main track per kept language, accessory tracks of kept languages kept.',
  style: { borderColor: '#6efefc' },
  tags: 'audio',
  isStartPlugin: false,
  pType: '',
  requiresVersion: '2.11.01',
  sidebarPosition: -1,
  icon: '',
  inputs: [
    {
      label: 'Household languages', name: 'keepLanguages', type: 'string', defaultValue: 'fre',
      inputUI: { type: 'text' }, tooltip: 'Comma-separated ISO 639 codes kept on every file',
    },
    {
      label: 'Regional variant titles', name: 'variantTitles', type: 'string',
      defaultValue: '\\bVFQ\\b|qu[ée]bec|canad', inputUI: { type: 'text' },
      tooltip: 'Case-insensitive regular expression: a main track of a kept language whose title '
        + 'matches is dropped when the same language has a main track that does not match',
    },
  ],
  outputs: [{ number: 1, tooltip: 'Continue' }],
});
exports.details = details;

const DISPLAY = new Intl.DisplayNames(['en'], { type: 'language' });
const flag = (stream, name) => Number((stream.disposition || {})[name]) === 1;
const title = (stream) => ((stream.tags || {}).title || '');
const OWN_TITLES = ['AAC 2.0 (normalized)', 'AAC 2.0 (normalisé)'];
const isOwn = (s) => OWN_TITLES.includes(title(s));
const isAccessory = (s) => flag(s, 'comment') || flag(s, 'visual_impaired') || flag(s, 'descriptions');

// English name of the base language of a tag ("fre-CA" -> "French"), or null
// for untagged, undetermined or unparseable tags.
const languageName = (tag) => {
  if (!tag) return null;
  try {
    const base = new Intl.Locale(Intl.getCanonicalLocales(String(tag))[0]).language;
    if (['und', 'mul', 'zxx', 'mis'].includes(base)) return null;
    const name = DISPLAY.of(base);
    return name && name !== base ? name : null;
  } catch (err) {
    return null;
  }
};
exports.languageName = languageName;
// Radarr/Sonarr qualify some names ("Portuguese (Brazil)"); the tracks only
// carry the base language.
const baseName = (name) => (name ? String(name).replace(/\s*\(.*\)\s*$/, '') : null);

// The main mix is the one with the most channels; the codec only decides
// between mixes of the same width. Ranked codec first, a lossless 2.0 downmix
// (John Carter: FLAC 2.0 "Source: DTS-HD HR 7.1") beat the 7.1 it came from.
const codecRank = (s) => {
  const codec = s.codec_name;
  const profile = String(s.profile || '');
  if (['truehd', 'mlp', 'flac'].includes(codec) || codec.startsWith('pcm_')) return 6;
  if (codec === 'dts') return /MA|HRA|HD/.test(profile) ? 6 : 5;
  return { eac3: 4, ac3: 3, aac: 2, opus: 2, vorbis: 2, mp3: 1, mp2: 1 }[codec] || 0;
};
const better = (a, b) => (Number(b.channels) - Number(a.channels))
  || (codecRank(b) - codecRank(a))
  || (Number(b.bit_rate || 0) - Number(a.bit_rate || 0))
  || (Number(flag(b, 'default')) - Number(flag(a, 'default')))
  || (a.order - b.order);

// Pure planning step, exported for tests. Returns the streams to drop, the
// stream that must become default (or null) and why nothing was done, if so.
const planAudioLanguages = (streams, originalLanguage, keepLanguages, variantRe) => {
  const audio = streams
    .map((s, order) => Object.assign({}, s, { order }))
    .filter((s) => s.codec_type === 'audio' && !s.removed);
  const nameOf = (s) => languageName((s.tags || {}).language);
  const original = baseName(originalLanguage);
  if (!original) return { remove: [], makeDefault: null, skipped: 'original language unknown' };
  if (!audio.some((s) => nameOf(s) === original)) {
    return { remove: [], makeDefault: null, skipped: `no audio track in the original language (${original})` };
  }
  const household = keepLanguages.map(languageName).filter(Boolean);
  const kept = [...new Set([...household, original])];
  const remove = audio.filter((s) => nameOf(s) && !kept.includes(nameOf(s)));
  kept.forEach((lang) => {
    let mains = audio.filter((s) => nameOf(s) === lang && !isAccessory(s) && !isOwn(s));
    const plain = mains.filter((s) => !variantRe.test(title(s)));
    if (plain.length > 0 && plain.length < mains.length) {
      remove.push(...mains.filter((s) => !plain.includes(s)));
      mains = plain;
    }
    if (mains.length > 1) remove.push(...mains.slice().sort(better).slice(1));
  });
  const removed = new Set(remove.map((s) => s.index));
  const left = audio.filter((s) => !removed.has(s.index));
  // A default track that goes leaves none, and ensureStereoPerLanguage reads
  // the primary language from the default: the best main track left in the
  // removed default's own language takes it, so a dropped duplicate never
  // changes the file's language (the 326 files of 2026-12-10). Only when that
  // language goes too does the household language, else the original, take it.
  let makeDefault = null;
  const lostDefault = remove.find((s) => flag(s, 'default'));
  if (lostDefault && !left.some((s) => flag(s, 'default'))) {
    const main = (lang) => left.filter((s) => nameOf(s) === lang && !isAccessory(s)).sort(better)[0];
    const order = [nameOf(lostDefault), ...kept].filter((lang) => lang && kept.includes(lang));
    const target = order.map(main).find(Boolean);
    makeDefault = target ? target.index : null;
  }
  return { remove: remove.map((s) => s.index), makeDefault, skipped: null };
};
exports.planAudioLanguages = planAudioLanguages;

// Original language of the work a file belongs to: Radarr by the movie folder
// (the file's parent), then Sonarr by the series folder (any ancestor). Paths
// differ between containers, so folders are matched by name. Unreachable or
// unconfigured services are errors: a job that silently kept every track would
// look like a policy decision.
const findOriginalLanguage = async (filePath, env = process.env, fetchImpl = fetch) => {
  const dirs = String(filePath).split('/').slice(0, -1).filter(Boolean);
  const folder = (p) => String(p).split('/').filter(Boolean).pop();
  for (const arr of ARR) {
    if (!env[arr.url] || !env[arr.key]) throw new Error(`${arr.url} and ${arr.key} must be set on the node`);
    const response = await fetchImpl(`${env[arr.url].replace(/\/$/, '')}${arr.path}`, {
      headers: { 'X-Api-Key': env[arr.key] },
    });
    if (!response.ok) throw new Error(`${arr.name} answered HTTP ${response.status}`);
    const byFolder = new Map((await response.json()).map((item) => [folder(item.path), item]));
    const candidates = arr.name === 'radarr' ? dirs.slice(-1) : dirs.slice().reverse();
    const match = candidates.map((d) => byFolder.get(d)).find(Boolean);
    if (match) return { source: arr.name, title: match.title, language: (match.originalLanguage || {}).name || null };
  }
  return { source: null, title: null, language: null };
};
exports.findOriginalLanguage = findOriginalLanguage;

const plugin = async (args) => {
  const lib = require('../../../../../methods/lib')();
  args.inputs = lib.loadDefaultValues(args.inputs, details);
  const command = args.variables.ffmpegCommand;
  if (!command || !command.init) {
    throw new Error('keepAudioLanguages must run after "Begin Command" (ffmpegCommandStart)');
  }
  const filePath = (args.originalLibraryFile || args.inputFileObj)._id;
  const work = await findOriginalLanguage(filePath);
  args.jobLog(work.source
    ? `Original language from ${work.source} ("${work.title}"): ${work.language}`
    : 'Not found in Radarr or Sonarr: audio tracks left as they are');
  const keep = String(args.inputs.keepLanguages).split(',').map((c) => c.trim()).filter(Boolean);
  const plan = planAudioLanguages(command.streams, work.language, keep, new RegExp(String(args.inputs.variantTitles), 'i'));
  if (plan.skipped) args.jobLog(`Audio languages untouched: ${plan.skipped}`);
  plan.remove.forEach((index) => {
    const stream = command.streams.find((s) => s.index === index);
    stream.removed = true;
    args.jobLog(`Dropping audio stream ${index} (${(stream.tags || {}).language || 'und'}, ${stream.codec_name} ${stream.channels} ch, "${title(stream)}")`);
  });
  if (plan.makeDefault !== null) {
    const stream = command.streams.find((s) => s.index === plan.makeDefault);
    stream.disposition = Object.assign({}, stream.disposition, { default: 1 });
    stream.outputArgs.push('-disposition:{outputIndex}', '+default');
    args.jobLog(`Audio stream ${plan.makeDefault} becomes the default track`);
  }
  if (plan.remove.length > 0) command.shouldProcess = true;
  return { outputFileObj: args.inputFileObj, outputNumber: 1, variables: args.variables };
};
exports.plugin = plugin;
