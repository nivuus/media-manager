// Local Tdarr flow plugins, driven through their real plugin() entry point
// with ffprobe-shaped streams modelled on files seen in the library.
//
// Run: node --test tests/tdarr_plugins.test.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const {
  load, video, audio, sub, run, live, audioOut, arg, added, isDefaultAfter,
} = require('./tdarr_harness.cjs');

const stereo = load('audio/ensureStereoPerLanguage/1.0.0');
const keepVideo = load('video/keepPrimaryVideo/1.0.0');
const setAside = load('subtitles/setAsideUnreadableSubtitles/1.0.0');

test('legacy file: 96 kHz track rebuilt, every language covered, one default', () => {
  // Casino Royale as the previous plugin left it.
  const { result, streams } = run(stereo, [
    audio(0, 'eng', 'aac', 2, { tags: { title: 'AAC 2.0 (normalisé)' }, disposition: { default: 1 } }),
    video(1),
    audio(3, 'eng', 'dts', 6, { disposition: { default: 1 } }),
    audio(5, 'fre', 'dts', 6),
    audio(12, 'eng', 'ac3', 2, { disposition: { comment: 1 } }),
    sub(13, 'eng'),
  ]);
  assert.equal(result.outputNumber, 1);
  assert.equal(streams.find((s) => s.index === 0).removed, true);
  const news = added(streams);
  assert.deepEqual(news.map((s) => [s.tags.language, s.mapArgs[1]]), [['eng', '0:3'], ['fre', '0:5']]);
  news.forEach((s) => {
    assert.equal(arg(s, '-c'), 'aac');
    assert.equal(arg(s, '-ar'), '48000');
    assert.equal(arg(s, '-metadata:s'), 'title=AAC 2.0 (normalized)');
    assert.match(arg(s, '-filter'), /^aformat=channel_layouts=stereo,loudnorm=.*,aresample=48000$/);
  });
  assert.deepEqual(audioOut(streams).filter(isDefaultAfter).map((s) => s.mapArgs[1]), ['0:3']);
  assert.equal(isDefaultAfter(news[0]), true);
  // Video stays first; new tracks lead the audio tracks.
  assert.deepEqual(live(streams).map((s) => s.codec_type).slice(0, 3), ['video', 'audio', 'audio']);
});

test('already compliant file is left untouched', () => {
  const { result, command } = run(stereo, [
    video(0),
    audio(1, 'fre', 'aac', 2, { tags: { title: 'AAC 2.0 (normalized)' }, disposition: { default: 1 } }),
    audio(2, 'fre', 'opus', 8),
  ]);
  assert.equal(result.outputNumber, 2);
  assert.equal(command.shouldProcess, false);
});

test('two default tracks are reduced to one without re-adding audio', () => {
  const { result, streams } = run(stereo, [
    video(0),
    audio(1, 'fre', 'aac', 2, { tags: { title: 'AAC 2.0 (normalized)' }, disposition: { default: 1 } }),
    audio(2, 'fre', 'opus', 8, { disposition: { default: 1 } }),
  ]);
  assert.equal(result.outputNumber, 1);
  assert.equal(added(streams).length, 0);
  assert.deepEqual(audioOut(streams).filter(isDefaultAfter).map((s) => s.index), [1]);
});

test('an original AAC stereo track covers its language; only the others get one', () => {
  const { streams } = run(stereo, [
    video(0),
    audio(1, 'fre', 'aac', 2, { disposition: { default: 1 } }),
    audio(2, 'eng', 'eac3', 6),
  ]);
  const news = added(streams);
  assert.deepEqual(news.map((s) => s.tags.language), ['eng']);
  assert.equal(isDefaultAfter(news[0]), false);
  assert.deepEqual(audioOut(streams).filter(isDefaultAfter).map((s) => s.index), [1]);
});

test('every language tag is handled the same way, untagged included', () => {
  const { streams } = run(stereo, [
    video(0),
    audio(1, 'jpn', 'flac', 6, { disposition: { default: 1 } }),
    audio(2, 'ara', 'eac3', 6),
    audio(3, 'kor', 'truehd', 8),
    audio(4, undefined, 'ac3', 6),
  ]);
  assert.deepEqual(added(streams).map((s) => (s.tags || {}).language || 'und'), ['jpn', 'ara', 'kor', 'und']);
});

test('duplicate normalized tracks of one language: the extra one is dropped', () => {
  const { streams } = run(stereo, [
    video(0),
    audio(1, 'fre', 'aac', 2, { tags: { title: 'AAC 2.0 (normalized)' }, disposition: { default: 1 } }),
    audio(2, 'fre', 'aac', 2, { tags: { title: 'AAC 2.0 (normalized)' } }),
    audio(3, 'fre', 'eac3', 6),
  ]);
  assert.deepEqual(streams.filter((s) => s.removed).map((s) => s.index), [2]);
  assert.equal(added(streams).length, 0);
});

test('a language present only as commentary gets no track', () => {
  const { streams } = run(stereo, [
    video(0),
    audio(1, 'fre', 'eac3', 6, { disposition: { default: 1 } }),
    audio(2, 'eng', 'ac3', 2, { disposition: { comment: 1 } }),
  ]);
  assert.deepEqual(added(streams).map((s) => s.tags.language), ['fre']);
});

test('a mono source gives a mono AAC track, not an upmix', () => {
  const { streams } = run(stereo, [video(0), audio(1, 'ita', 'mp2', 1, { disposition: { default: 1 } })]);
  const [only] = added(streams);
  assert.equal(arg(only, '-ac'), '1');
  assert.match(arg(only, '-filter'), /^aformat=channel_layouts=mono,/);
});

test('the richest default track of a language is the downmix source', () => {
  const { streams } = run(stereo, [
    video(0),
    audio(1, 'eng', 'ac3', 2),
    audio(2, 'eng', 'truehd', 8, { disposition: { default: 1 } }),
    audio(3, 'eng', 'dts', 6),
  ]);
  assert.equal(added(streams)[0].mapArgs[1], '0:2');
});

test('on the encode path the command already runs: output 1 either way', () => {
  const { result } = run(stereo, [
    video(0),
    audio(1, 'fre', 'aac', 2, { tags: { title: 'AAC 2.0 (normalized)' }, disposition: { default: 1 } }),
  ], true);
  assert.equal(result.outputNumber, 1);
});

test('keepPrimaryVideo drops a second video track but keeps cover images', () => {
  const { streams } = run(keepVideo, [
    video(0),
    video(1, { width: 1920, height: 1080 }),
    audio(2, 'eng', 'dts', 6),
    video(3, { codec_name: 'mjpeg', width: 600, height: 882 }),
  ]);
  assert.deepEqual(streams.filter((s) => s.removed).map((s) => s.index), [1]);
});

// A Matroska S_TEXT/WEBVTT track: ffmpeg has no codec for it, so Tdarr stores
// no codec_name (the ffprobe CLI prints "unknown").
const webvtt = (index, lang, extra = {}) => ({ index, codec_type: 'subtitle', tags: { language: lang }, disposition: { default: 0 }, ...extra });

test('setAsideUnreadableSubtitles drops WebVTT tracks from the command and records them', () => {
  const { result, streams, command, logs } = run(setAside, [
    video(0), audio(1, 'fre', 'eac3', 6), sub(2, 'fre'), webvtt(3, 'fre'), webvtt(4, 'eng', { codec_name: 'unknown' }),
  ]);
  assert.deepEqual(streams.filter((s) => s.removed).map((s) => s.index), [3, 4]);
  assert.equal(result.variables.user.unreadableSubtitleTracks, '3,4');
  assert.equal(result.outputNumber, 1);
  assert.equal(command.shouldProcess, false, 'setting tracks aside is no reason to process a file');
  assert.equal(logs.length, 2);
});

test('setAsideUnreadableSubtitles clears a stale value when every subtitle is readable', () => {
  const probed = [video(0), audio(1, 'eng', 'aac', 2), sub(2, 'eng')];
  const logs = [];
  const args = {
    inputs: {}, inputFileObj: { _id: '/media/x.mkv' }, jobLog: (m) => logs.push(m),
    variables: {
      user: { unreadableSubtitleTracks: '5', quality: '20' },
      ffmpegCommand: { init: true, shouldProcess: false, streams: probed.map((s) => ({ ...s, removed: false })) },
    },
  };
  const result = setAside.plugin(args);
  assert.equal(result.variables.user.unreadableSubtitleTracks, '');
  assert.equal(result.variables.user.quality, '20', 'other flow variables are kept');
  assert.equal(args.variables.ffmpegCommand.streams.some((s) => s.removed), false);
});

test('setAsideUnreadableSubtitles refuses to run before Begin Command', () => {
  assert.throws(() => setAside.plugin({ inputs: {}, jobLog: () => {}, variables: {} }), /Begin Command/);
});

// The DTS decoder emits its last frame in s32p after fltp; ffmpeg rebuilds the
// filter graph for that one frame, and loudnorm turns a lone silent frame into
// NaN, which the AAC encoder rejects (4 jobs failed seconds before the end).
// Decoding the DTS core only keeps one sample format for the whole stream.
test('a DTS source is decoded core-only, other codecs are left alone', () => {
  const { streams } = run(stereo, [
    video(0), audio(1, 'fre', 'eac3', 6), audio(2, 'rus', 'dts', 6),
  ]);
  const byLang = Object.fromEntries(added(streams).map((s) => [s.tags.language, s]));
  assert.deepEqual(byLang.rus.inputArgs, ['-core_only:2', '1']);
  assert.deepEqual(byLang.fre.inputArgs, []);
});

// Scrubs S01E21: the main mix is AC-3 stereo, and an AAC stereo commentary
// track carries no comment disposition. That track used to cover the
// language, so the file never got its normalised track, nor a default.
test('an unflagged secondary AAC stereo track does not stand in for the main mix', () => {
  const { result, streams } = run(stereo, [
    video(0),
    audio(1, 'eng', 'ac3', 2),
    audio(2, 'eng', 'aac', 2),
  ]);
  assert.equal(result.outputNumber, 1);
  const news = added(streams);
  assert.deepEqual(news.map((s) => s.mapArgs[1]), ['0:1']);
  assert.deepEqual(audioOut(streams).filter(isDefaultAfter), news);
});

test('a 5.1 main mix gets a downmix even when a stereo AAC track of its language follows', () => {
  const { streams } = run(stereo, [
    video(0),
    audio(1, 'fre', 'eac3', 6, { disposition: { default: 1 } }),
    audio(2, 'fre', 'aac', 2),
  ]);
  assert.deepEqual(added(streams).map((s) => s.mapArgs[1]), ['0:1']);
});

test('a file with no default audio track gets exactly one, on its primary track', () => {
  // Top Gear France S05E08: one untagged AAC stereo track, nothing flagged.
  const { result, streams } = run(stereo, [video(0), audio(1, undefined, 'aac', 2)]);
  assert.equal(result.outputNumber, 1);
  assert.equal(added(streams).length, 0);
  assert.deepEqual(audioOut(streams).filter(isDefaultAfter).map((s) => s.index), [1]);
});

test('with no default flagged, the primary language wins over the order of our own tracks', () => {
  const { streams } = run(stereo, [
    video(0),
    audio(1, 'eng', 'aac', 2),
    audio(2, 'fre', 'aac', 2, { tags: { title: 'AAC 2.0 (normalized)' } }),
    audio(3, 'fre', 'ac3', 6),
  ]);
  assert.equal(added(streams).length, 0);
  assert.deepEqual(audioOut(streams).filter(isDefaultAfter).map((s) => s.index), [1]);
});

test('keepPrimaryVideo marks the command as having work only when it drops a stream', () => {
  const dropped = run(keepVideo, [video(0), video(1), audio(2, 'eng', 'aac', 2)]);
  assert.equal(dropped.command.shouldProcess, true);
  const untouched = run(keepVideo, [video(0), audio(1, 'eng', 'aac', 2), video(2, { codec_name: 'png' })]);
  assert.equal(untouched.command.shouldProcess, false);
});

test('on the compatibility path a dropped second video makes the stereo step process the file', () => {
  const probed = [
    video(0), video(1, { width: 1920, height: 1080 }),
    audio(2, 'fre', 'aac', 2, { tags: { title: 'AAC 2.0 (normalized)' }, disposition: { default: 1 } }),
  ];
  const first = run(keepVideo, probed);
  const args = {
    inputs: {}, inputFileObj: { _id: '/media/x.mkv' }, jobLog: () => {},
    variables: { ffmpegCommand: first.command },
  };
  assert.equal(stereo.plugin(args).outputNumber, 1);
});

// What ffmpeg writes for a planned command, probed again: live streams in
// command order, renumbered, with the dispositions the arguments set.
const materialize = (streams) => live(streams).map((s, index) => ({
  ...s,
  index,
  disposition: { ...(s.disposition || {}), default: isDefaultAfter(s) ? 1 : 0 },
  mapArgs: undefined,
  inputArgs: undefined,
  outputArgs: undefined,
  removed: undefined,
}));

// A plan applied once must be final: the next requeue finds nothing to do and
// keeps the same default language. The first version derived the primary
// language from the source tracks only; after a first run had moved the
// default onto the French stereo track, the second run took the English
// original as primary and moved the default to English.
const STABILITY_CASES = {
  'French default on the 5.1 source, English original first (Scrubs 2026)': [
    video(0),
    audio(1, 'eng', 'eac3', 6, { tags: { title: 'VO' } }),
    audio(2, 'fre', 'eac3', 6, { tags: { title: 'VF' }, disposition: { default: 1 } }),
  ],
  'no default anywhere, two languages': [video(0), audio(1, 'eng', 'eac3', 6), audio(2, 'fre', 'ac3', 2)],
  'unflagged commentary behind a stereo AC-3 main track (Scrubs S01E21)': [
    video(0), audio(1, 'eng', 'ac3', 2), audio(2, 'eng', 'aac', 2),
  ],
  'legacy 96 kHz track (Casino Royale)': [
    audio(0, 'eng', 'aac', 2, { tags: { title: 'AAC 2.0 (normalisé)' }, disposition: { default: 1 } }),
    video(1),
    audio(3, 'eng', 'dts', 6, { disposition: { default: 1 } }),
    audio(5, 'fre', 'dts', 6),
    audio(12, 'eng', 'ac3', 2, { disposition: { comment: 1 } }),
  ],
  'Japanese default, then Arabic and untagged': [
    video(0), audio(1, 'ara', 'eac3', 6), audio(2, 'jpn', 'flac', 6, { disposition: { default: 1 } }),
    audio(3, undefined, 'ac3', 6),
  ],
};

Object.entries(STABILITY_CASES).forEach(([name, probed]) => {
  test(`a second run changes nothing: ${name}`, () => {
    const first = run(stereo, probed);
    const output = materialize(first.streams);
    const defaults = output.filter((s) => s.codec_type === 'audio' && s.disposition.default === 1);
    assert.equal(defaults.length, 1, 'exactly one default after the first run');
    const second = run(stereo, output);
    assert.equal(second.result.outputNumber, 2, 'nothing left to do');
    assert.equal(added(second.streams).length, 0);
  });
});

test('the default stays on the language a first run chose (Scrubs 2026 after the first run)', () => {
  const { result } = run(stereo, [
    video(0),
    audio(1, 'fre', 'aac', 2, { tags: { title: 'AAC 2.0 (normalized)' }, disposition: { default: 1 } }),
    audio(2, 'eng', 'aac', 2, { tags: { title: 'AAC 2.0 (normalized)' } }),
    audio(3, 'eng', 'eac3', 6, { tags: { title: 'VO' } }),
    audio(4, 'fre', 'eac3', 6, { tags: { title: 'VF' } }),
  ]);
  assert.equal(result.outputNumber, 2);
});
