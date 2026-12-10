// Local Tdarr flow plugins that read or rewrite stream metadata:
// clearStaleStatisticsTags and checkVideoStreamBitrate.
//
// checkVideoStreamBitrate runs ffprobe. The tests give it a stand-in ffprobe
// (a Node script beside a pretend ffmpeg) that prints packet sizes, so they
// run without ffmpeg; one more test uses the real ffprobe when it is there.
//
// Run: node --test tests/tdarr_stream_plugins.test.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const childProcess = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {
  load, video, audio, run, added,
} = require('./tdarr_harness.cjs');

const stats = load('ffmpegCommand/clearStaleStatisticsTags/1.0.0');
const stereo = load('audio/ensureStereoPerLanguage/1.0.0');
const measure = load('video/checkVideoStreamBitrate/1.0.0');

const MKVMERGE_STATS = {
  BPS: '4223819', NUMBER_OF_BYTES: '41435136', NUMBER_OF_FRAMES: '40464', DURATION: '00:21:34.8',
  _STATISTICS_WRITING_APP: "mkvmerge v102.0 ('Little Houses') 64-bit",
  _STATISTICS_WRITING_DATE_UTC: '2026-12-10 08:02:17', _STATISTICS_TAGS: 'BPS DURATION NUMBER_OF_FRAMES NUMBER_OF_BYTES',
};
const cleared = (stream) => stream.outputArgs
  .filter((a, i) => stream.outputArgs[i - 1] === '-metadata:s:{outputIndex}' && a.endsWith('='))
  .map((a) => a.slice(0, -1)).sort();

test('a re-encoded stream loses the statistics tags of its source, DURATION and others kept', () => {
  const { streams } = run(stats, [
    video(0, { tags: { ...MKVMERGE_STATS, 'BPS-eng': '1', title: 'Main' } }),
    audio(1, 'eng', 'truehd', 8, { tags: { ...MKVMERGE_STATS } }),
  ]);
  // Not encoded yet: nothing to clear.
  assert.deepEqual(streams.map(cleared), [[], []]);

  const encoded = run(stats, [video(0, { tags: { ...MKVMERGE_STATS, 'BPS-eng': '1', title: 'Main' } })]);
  encoded.command.streams[0].outputArgs = ['-c:{outputIndex}', 'hevc_nvenc'];
  stats.plugin({ inputs: {}, jobLog: () => {}, inputFileObj: {}, variables: { ffmpegCommand: encoded.command } });
  assert.deepEqual(cleared(encoded.command.streams[0]), ['BPS', 'BPS-eng', 'NUMBER_OF_BYTES', 'NUMBER_OF_FRAMES',
    '_STATISTICS_TAGS', '_STATISTICS_WRITING_APP', '_STATISTICS_WRITING_DATE_UTC']);
});

test('the stereo track downmixed from a TrueHD source does not keep the TrueHD figures', () => {
  const probed = [video(0), audio(1, 'eng', 'truehd', 8, { tags: { ...MKVMERGE_STATS }, disposition: { default: 1 } })];
  const first = run(stereo, probed);
  const args = { inputs: {}, inputFileObj: {}, jobLog: () => {}, variables: { ffmpegCommand: first.command } };
  stats.plugin(args);
  const [aac] = added(first.command.streams);
  assert.ok(cleared(aac).includes('BPS'));
  assert.ok(cleared(aac).includes('NUMBER_OF_BYTES'));
  const source = first.command.streams.find((s) => s.index === 1);
  assert.deepEqual(cleared(source), [], 'the copied TrueHD track keeps its true figures');
});

test('copied streams and removed streams are left alone', () => {
  const { command } = run(stats, [video(0, { tags: { ...MKVMERGE_STATS } })]);
  command.streams[0].outputArgs = ['-c:{outputIndex}', 'copy'];
  stats.plugin({ inputs: {}, jobLog: () => {}, inputFileObj: {}, variables: { ffmpegCommand: command } });
  assert.deepEqual(command.streams[0].outputArgs, ['-c:{outputIndex}', 'copy']);
});

test('clearStaleStatisticsTags refuses to run before Begin Command', () => {
  assert.throws(() => stats.plugin({ inputs: {}, jobLog: () => {}, variables: {} }), /Begin Command/);
});

// --- checkVideoStreamBitrate ---

const FAKE_PROBE = `#!/usr/bin/env node
const fs = require('fs');
fs.writeFileSync(process.env.FAKE_PROBE_ARGS, JSON.stringify(process.argv.slice(2)));
if (process.env.FAKE_PROBE_FAIL) { process.stderr.write('Invalid data found'); process.exit(1); }
const sizes = process.env.FAKE_PROBE_SIZES.split(',');
// Packets split across write boundaries, as a real pipe delivers them.
process.stdout.write(sizes.join('\\n').slice(0, 3));
process.stdout.write(sizes.join('\\n').slice(3) + '\\n');
`;

const fakeTools = () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'tdarr-probe-'));
  fs.writeFileSync(path.join(dir, 'tdarr-ffprobe'), FAKE_PROBE, { mode: 0o755 });
  return { dir, ffmpeg: path.join(dir, 'tdarr-ffmpeg'), argsFile: path.join(dir, 'args.json') };
};

const measureArgs = (ffmpegPath, probe, maxMbps) => ({
  inputs: { maxMbps }, ffmpegPath, jobLog: () => {}, variables: {},
  inputFileObj: { _id: '/media/Movies/Film (2026)/Film (2026).mkv', ffProbeData: probe },
});

// Spider-Man Brand New Day as the audit found it: 22 Mbit/s overall, of which
// the video is about 2. 10 s of 2.5 MB packets = 2 Mbit/s.
const film = {
  format: { duration: '10.0', bit_rate: '21968517' },
  streams: [
    video(0, { codec_name: 'mjpeg', disposition: { attached_pic: 1 } }),
    video(1),
    audio(2, 'eng', 'truehd', 8),
  ],
};

test('ffprobe is found beside ffmpeg, under the matching name', () => {
  assert.equal(measure.ffprobeBeside('tdarr-ffmpeg'), 'tdarr-ffprobe');
  assert.equal(measure.ffprobeBeside('/usr/lib/jellyfin-ffmpeg/ffmpeg'), '/usr/lib/jellyfin-ffmpeg/ffprobe');
  assert.throws(() => measure.ffprobeBeside('/usr/bin/avconv'), /ffprobe path/);
  assert.throws(() => measure.ffprobeBeside(''), /ffprobe path/);
});

test('the video stream alone is measured: heavy audio no longer sends a file to the encoder', async () => {
  const tools = fakeTools();
  process.env.FAKE_PROBE_ARGS = tools.argsFile;
  process.env.FAKE_PROBE_SIZES = Array(10).fill('250000').join(',');
  delete process.env.FAKE_PROBE_FAIL;
  const result = await measure.plugin(measureArgs(tools.ffmpeg, film, '20'));
  assert.equal(result.outputNumber, 1);
  const argv = JSON.parse(fs.readFileSync(tools.argsFile));
  assert.deepEqual(argv.slice(0, 7), ['-v', 'error', '-select_streams', '1', '-show_entries', 'packet=size', '-of']);
  assert.equal(argv[argv.length - 1], '/media/Movies/Film (2026)/Film (2026).mkv', 'cover image skipped, path passed whole');
});

test('a video stream above the maximum goes to output 2', async () => {
  const tools = fakeTools();
  process.env.FAKE_PROBE_ARGS = tools.argsFile;
  process.env.FAKE_PROBE_SIZES = Array(10).fill('3000000').join(','); // 24 Mbit/s
  delete process.env.FAKE_PROBE_FAIL;
  assert.equal((await measure.plugin(measureArgs(tools.ffmpeg, film, '20'))).outputNumber, 2);
});

test('an ffprobe failure fails the job instead of guessing', async () => {
  const tools = fakeTools();
  process.env.FAKE_PROBE_ARGS = tools.argsFile;
  process.env.FAKE_PROBE_FAIL = '1';
  await assert.rejects(measure.plugin(measureArgs(tools.ffmpeg, film, '20')), /code 1: Invalid data found/);
  delete process.env.FAKE_PROBE_FAIL;
});

test('a file without a usable duration fails the job', async () => {
  const noDuration = { ...film, format: {} };
  await assert.rejects(measure.plugin(measureArgs('tdarr-ffmpeg', noDuration, '20')), /duration/);
});

const hasFfmpeg = ['ffmpeg', 'ffprobe'].every((tool) => childProcess.spawnSync(tool, ['-version']).status === 0);
test('the real ffprobe agrees with the packet sizes ffmpeg wrote', { skip: !hasFfmpeg && 'ffmpeg not installed' }, async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'tdarr-real-'));
  const file = path.join(dir, 'sample.mkv');
  childProcess.execFileSync('ffmpeg', ['-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=320x240:d=4:r=25',
    '-f', 'lavfi', '-i', 'sine=d=4', '-c:v', 'libx264', '-b:v', '800k', '-c:a', 'ac3', '-b:a', '640k', file]);
  const { bytes, packets } = await measure.measureStreamBytes('ffprobe', file, 0);
  assert.equal(packets, 100);
  const mbps = (bytes * 8) / 4 / 1e6;
  assert.ok(mbps > 0.4 && mbps < 1.6, `video measured at ${mbps} Mbit/s, the 640k audio left out`);
});
