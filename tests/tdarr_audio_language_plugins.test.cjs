// Local Tdarr flow plugins of the audio language policy: flagAccessoryAudio
// and keepAudioLanguages (kept: household languages + the original language
// recorded by Radarr/Sonarr; one main track per kept language).
//
// Run: node --test tests/tdarr_audio_language_plugins.test.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const {
  load, video, audio, run, live, audioOut, isDefaultAfter,
} = require('./tdarr_harness.cjs');

const flagger = load('audio/flagAccessoryAudio/1.0.0');
const languages = load('audio/keepAudioLanguages/1.0.0');
const stereo = load('audio/ensureStereoPerLanguage/1.0.0');

const VARIANTS = /\bVFQ\b|qu[ée]bec|canad/i;
const plan = (streams, original, keep = ['fre']) => languages.planAudioLanguages(streams, original, keep, VARIANTS);
const named = (index, lang, codec, channels, titleText, extra = {}) => audio(index, lang, codec, channels,
  { ...extra, tags: { title: titleText, ...(extra.tags || {}) } });

test('any ISO 639 form of a language reads as one name; unknown tags read as none', () => {
  for (const tag of ['fre', 'fra', 'fr', 'fr-CA', 'FRE']) assert.equal(languages.languageName(tag), 'French');
  assert.equal(languages.languageName('ger'), languages.languageName('deu'));
  assert.equal(languages.languageName('jpn'), 'Japanese');
  for (const tag of [undefined, '', 'und', 'mul', 'zxx', '###']) assert.equal(languages.languageName(tag), null);
});

test('an English film keeps French and English, drops the other languages', () => {
  const p = plan([video(0), audio(1, 'eng', 'dts', 6), audio(2, 'fre', 'ac3', 6), audio(3, 'ger', 'ac3', 6),
    audio(4, 'spa', 'ac3', 6)], 'English');
  assert.deepEqual(p.remove.sort(), [3, 4]);
  assert.equal(p.skipped, null);
});

test('a French film drops the English dub: the original language, not English, is kept', () => {
  const p = plan([video(0), audio(1, 'fre', 'eac3', 6, { disposition: { default: 1 } }), audio(2, 'eng', 'aac', 6),
    audio(3, 'eng', 'aac', 2)], 'French');
  assert.deepEqual(p.remove.sort(), [2, 3]);
});

test('a Japanese anime keeps Japanese and French, whatever order the tracks are in', () => {
  const p = plan([video(0), audio(1, 'eng', 'eac3', 2), audio(2, 'fre', 'aac', 2), audio(3, 'jpn', 'aac', 2)], 'Japanese');
  assert.deepEqual(p.remove, [1]);
});

test('within a kept language the best main track stays: most channels, then lossless', () => {
  const p = plan([video(0), audio(1, 'fre', 'ac3', 6), audio(2, 'fre', 'truehd', 8), audio(3, 'fre', 'eac3', 6),
    audio(4, 'eng', 'dts', 6, { }), audio(5, 'eng', 'dts', 8)], 'English');
  assert.deepEqual(p.remove.sort(), [1, 3, 4]);
  const sameWidth = plan([video(0), audio(1, 'eng', 'eac3', 6), audio(2, 'eng', 'truehd', 6)], 'English');
  assert.deepEqual(sameWidth.remove, [1], 'same width: the lossless mix wins');
  const johnCarter = plan([video(0), audio(1, 'eng', 'dts', 8, {}), named(2, 'fre', 'dts', 6, 'Français VFF (DTS-HD HR 7.1)'),
    named(3, 'fre', 'flac', 2, 'Français VFF (HDS Master 2.0 - Source: DTS-HD HR 7.1)')], 'English');
  assert.deepEqual(johnCarter.remove, [3], 'a lossless stereo downmix never replaces the surround mix');
  const ma = plan([video(0), audio(1, 'eng', 'truehd', 6), audio(2, 'eng', 'dts', 8, { })].map((s, i) => (
    i === 2 ? { ...s, profile: 'DTS-HD MA' } : s)), 'English');
  assert.deepEqual(ma.remove, [1], 'DTS-HD MA ranks with TrueHD; the 8-channel one wins');
});

test('accessory tracks and our own stereo tracks of a kept language are never counted as duplicates', () => {
  const p = plan([video(0), audio(1, 'fre', 'ac3', 6),
    audio(2, 'fre', 'ac3', 6, { disposition: { visual_impaired: 1 } }),
    audio(3, 'eng', 'ac3', 2, { disposition: { comment: 1 } }),
    named(4, 'fre', 'aac', 2, 'AAC 2.0 (normalized)'), audio(5, 'eng', 'dts', 6),
    audio(6, 'ger', 'ac3', 2, { disposition: { comment: 1 } })], 'English');
  assert.deepEqual(p.remove, [6], 'only the commentary in a dropped language goes');
});

test('the Quebec dub goes when a France dub exists, even with a better codec', () => {
  const p = plan([video(0), named(1, 'fre', 'eac3', 6, 'VFQ'), named(2, 'fre', 'ac3', 6, 'VFF'), audio(3, 'eng', 'dts', 6)], 'English');
  assert.deepEqual(p.remove, [1]);
  const onlyQuebec = plan([video(0), named(1, 'fre', 'eac3', 6, 'French (Canadien)'), audio(2, 'eng', 'dts', 6)], 'English');
  assert.deepEqual(onlyQuebec.remove, [], 'a Quebec dub alone is the French track');
});

test('nothing is removed when the original language is unknown or matches no track', () => {
  const streams = [video(0), audio(1, undefined, 'aac', 2), audio(2, 'ger', 'ac3', 6)];
  assert.deepEqual(plan(streams, null).remove, []);
  assert.match(plan(streams, null).skipped, /unknown/);
  const unmatched = plan(streams, 'English');
  assert.deepEqual(unmatched.remove, [], 'Doctor Who tagged German only: left alone');
  assert.match(unmatched.skipped, /English/);
});

test('a qualified name from Radarr matches the base language of the tracks', () => {
  const p = plan([video(0), audio(1, 'por', 'ac3', 6), audio(2, 'eng', 'ac3', 6)], 'Portuguese (Brazil)');
  assert.deepEqual(p.remove, [2]);
});

test('untagged tracks are never removed', () => {
  const p = plan([video(0), audio(1, 'eng', 'ac3', 6), audio(2, undefined, 'ac3', 6), audio(3, 'ita', 'ac3', 6)], 'English');
  assert.deepEqual(p.remove, [3]);
});

test('when the default track goes, the household language takes the default', () => {
  const p = plan([video(0), audio(1, 'ger', 'ac3', 6, { disposition: { default: 1 } }), audio(2, 'eng', 'dts', 6),
    audio(3, 'fre', 'ac3', 6)], 'English');
  assert.deepEqual(p.remove, [1]);
  assert.equal(p.makeDefault, 3);
  const sameLanguage = plan([video(0), audio(1, 'eng', 'ac3', 6, { disposition: { default: 1 } }), audio(2, 'eng', 'truehd', 8),
    audio(3, 'fre', 'ac3', 6)], 'English');
  assert.deepEqual(sameLanguage.remove, [1]);
  assert.equal(sameLanguage.makeDefault, 2, 'a dropped duplicate leaves the default in its own language');
  const kept = plan([video(0), audio(1, 'fre', 'ac3', 6, { disposition: { default: 1 } }), audio(2, 'ger', 'ac3', 6)], 'German');
  assert.equal(kept.makeDefault, null, 'a default that stays is not moved');
});

test('a second plan on what the first one kept removes nothing', () => {
  const streams = [video(0), named(1, 'fre', 'eac3', 6, 'VFQ'), named(2, 'fre', 'ac3', 6, 'VFF'),
    audio(3, 'eng', 'truehd', 8, { disposition: { default: 1 } }), audio(4, 'eng', 'ac3', 6), audio(5, 'spa', 'ac3', 6)];
  const first = plan(streams, 'English');
  const left = streams.filter((s) => !first.remove.includes(s.index));
  assert.deepEqual(plan(left, 'English').remove, []);
});

const RADARR = [{ title: 'Deadpool', path: '/data/Movies/Deadpool (2016)', originalLanguage: { name: 'English' } }];
const SONARR = [{ title: 'Kaamelott', path: '/data/TV Shows/Kaamelott', originalLanguage: { name: 'French' } }];
const ENV = { RADARR_URL: 'http://radarr:7878', RADARR_API_KEY: 'r', SONARR_URL: 'http://sonarr:8989/', SONARR_API_KEY: 's' };
const fakeFetch = (bodies, calls = []) => async (url, options) => {
  calls.push({ url, key: options.headers['X-Api-Key'] });
  const body = url.includes('7878') ? bodies.radarr : bodies.sonarr;
  return body === 500 ? { ok: false, status: 500 } : { ok: true, json: async () => body };
};

test('a movie is found in Radarr by its folder, a series in Sonarr by its series folder', async () => {
  const calls = [];
  const fetchImpl = fakeFetch({ radarr: RADARR, sonarr: SONARR }, calls);
  const movie = await languages.findOriginalLanguage('/media/Movies/Deadpool (2016)/Deadpool (2016).mkv', ENV, fetchImpl);
  assert.deepEqual(movie, { source: 'radarr', title: 'Deadpool', language: 'English' });
  assert.deepEqual(calls, [{ url: 'http://radarr:7878/api/v3/movie', key: 'r' }]);
  const episode = await languages.findOriginalLanguage('/media/TV Shows/Kaamelott/Saison 4/Kaamelott - S04E44.mkv', ENV, fetchImpl);
  assert.equal(episode.source, 'sonarr');
  assert.equal(episode.language, 'French');
  assert.equal(calls[2].url, 'http://sonarr:8989/api/v3/series', 'trailing slash of the URL tolerated');
  const unknown = await languages.findOriginalLanguage('/media/Movies/Nope (2030)/Nope.mkv', ENV, fetchImpl);
  assert.deepEqual(unknown, { source: null, title: null, language: null });
});

test('an unconfigured or failing Radarr/Sonarr fails the job instead of keeping every track', async () => {
  await assert.rejects(languages.findOriginalLanguage('/media/Movies/x/x.mkv', {}, fakeFetch({ radarr: [], sonarr: [] })),
    /RADARR_URL and RADARR_API_KEY must be set/);
  await assert.rejects(languages.findOriginalLanguage('/media/Movies/x/x.mkv', ENV, fakeFetch({ radarr: 500, sonarr: [] })),
    /radarr answered HTTP 500/);
});

test('unflagged audio description and commentary tracks are flagged from their title; flags are only ever added', () => {
  const ad = /\bAD\b|descri|audio.?desc/i;
  const comment = /comment|kommentar/i;
  const kind = (titleText, disposition = {}) => flagger.accessoryKind(named(1, 'fre', 'ac3', 2, titleText, { disposition }), ad, comment);
  assert.equal(kind('VFF AD'), 'visual_impaired');
  assert.equal(kind('French (Audio-Description)'), 'visual_impaired');
  assert.equal(kind('European (Descriptive)'), 'visual_impaired');
  assert.equal(kind('Commentaire du réalisateur'), 'comment');
  assert.equal(kind('VFF'), null);
  assert.equal(kind('ADVENTURE MIX'), null, 'AD must be a word of its own');
  assert.equal(kind('VFF AD', { comment: 1 }), null, 'an already flagged track is left as it is');
});

const FILE = '/media/Movies/Deadpool (2016)/Deadpool (2016).mkv';
const probed = () => [video(0),
  named(1, 'fre', 'eac3', 6, 'VFF AD'), named(2, 'fre', 'ac3', 6, 'VFF', { disposition: { default: 1 } }),
  audio(3, 'eng', 'dts', 6), audio(4, 'ita', 'ac3', 6)];

test('the chain flag -> languages -> stereo keeps the film mix, the audio description and one default', async () => {
  const saved = { env: { ...process.env }, fetch: globalThis.fetch };
  Object.assign(process.env, ENV);
  globalThis.fetch = fakeFetch({ radarr: RADARR, sonarr: SONARR });
  try {
    const { command } = run({ plugin: () => null }, probed());
    const logs = [];
    const args = { inputs: {}, inputFileObj: { _id: FILE }, jobLog: (m) => logs.push(m), variables: { ffmpegCommand: command } };
    flagger.plugin(args);
    await languages.plugin(args);
    stereo.plugin(args);
    assert.ok(logs.some((l) => /Original language from radarr \("Deadpool"\): English/.test(l)));
    assert.ok(command.shouldProcess);
    const kept = audioOut(command.streams);
    assert.deepEqual(kept.filter((s) => s.mapArgs[1] === `0:${s.index}`).map((s) => s.index).sort(),
      [1, 2, 3], 'the Italian track goes; the AC3 VFF stays although the audio description is E-AC3');
    assert.equal(kept.filter(isDefaultAfter).length, 1, 'exactly one default audio track');
    assert.ok(live(command.streams).some((s) => s.codec_type === 'video'));

    // Without the flagger the unflagged audio description would pass for the better French mix.
    const bare = run({ plugin: () => null }, probed()).command;
    await languages.plugin({ inputs: {}, inputFileObj: { _id: FILE }, jobLog: () => {}, variables: { ffmpegCommand: bare } });
    assert.ok(bare.streams.find((s) => s.index === 2).removed, 'documents why flagAccessoryAudio must run first');
  } finally {
    process.env = saved.env;
    globalThis.fetch = saved.fetch;
  }
});

test('a file whose only change is a dropped language still goes to Execute, not to "already compatible"', async () => {
  const saved = { env: { ...process.env }, fetch: globalThis.fetch };
  Object.assign(process.env, ENV);
  globalThis.fetch = fakeFetch({ radarr: RADARR, sonarr: SONARR });
  try {
    const own = { tags: { title: 'AAC 2.0 (normalized)' } };
    const { command } = run({ plugin: () => null }, [video(0),
      audio(1, 'eng', 'dts', 6), audio(2, 'eng', 'aac', 2, own),
      audio(3, 'fre', 'ac3', 6), audio(4, 'fre', 'aac', 2, { ...own, disposition: { default: 1 } }),
      audio(5, 'ger', 'ac3', 6)]);
    const args = { inputs: {}, inputFileObj: { _id: FILE }, jobLog: () => {}, variables: { ffmpegCommand: command } };
    const before = run(stereo, command.streams.filter((s) => s.index !== 5));
    assert.equal(before.result.outputNumber, 2, 'without the German track the file is already compatible');
    flagger.plugin(args);
    await languages.plugin(args);
    assert.equal(stereo.plugin(args).outputNumber, 1);
  } finally {
    process.env = saved.env;
    globalThis.fetch = saved.fetch;
  }
});

test('a default moved by keepAudioLanguages and then by the stereo step reaches ffmpeg as one value per stream', async () => {
  const saved = { env: { ...process.env }, fetch: globalThis.fetch };
  Object.assign(process.env, ENV);
  globalThis.fetch = fakeFetch({ radarr: RADARR, sonarr: SONARR });
  try {
    // Midnight Mass shape: a French AAC stereo source is default, the E-AC3 French mix is better.
    const { command } = run({ plugin: () => null }, [video(0),
      named(1, 'fre', 'aac', 2, 'French', { disposition: { default: 1 } }), audio(2, 'eng', 'aac', 2, { tags: { title: 'AAC 2.0 (normalized)' } }),
      named(3, 'fre', 'eac3', 6, 'French'), named(4, 'eng', 'eac3', 6, 'English')]);
    const args = { inputs: {}, inputFileObj: { _id: FILE }, jobLog: () => {}, variables: { ffmpegCommand: command } };
    flagger.plugin(args);
    await languages.plugin(args);
    assert.ok(command.streams.find((s) => s.index === 1).removed);
    stereo.plugin(args);
    const kept = audioOut(command.streams);
    for (const s of kept) {
      assert.ok(s.outputArgs.filter((a) => a === '-disposition:{outputIndex}').length <= 1, `stream ${s.index}: one disposition`);
    }
    const defaults = kept.filter(isDefaultAfter);
    assert.equal(defaults.length, 1);
    assert.equal(defaults[0].tags.language, 'fre', 'the default stays French');
  } finally {
    process.env = saved.env;
    globalThis.fetch = saved.fetch;
  }
});
