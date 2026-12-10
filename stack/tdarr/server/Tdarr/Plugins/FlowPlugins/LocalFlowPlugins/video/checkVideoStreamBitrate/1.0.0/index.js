"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.plugin = exports.details = exports.measureStreamBytes = exports.ffprobeBeside = void 0;

// Measures the bitrate of the primary video stream from its packets, and
// routes on it.
//
// The bitrate guard decides whether re-encoding the video is worth it, so it
// must look at the video alone. The overall bitrate counts every audio track:
// a film carrying 22 of them (TrueHD, three DTS-HD MA, nine AC-3...) sat at
// 22 Mbit/s with about 2 Mbit/s of video, above the 1080p threshold forever,
// and every requeue re-encoded its video once more for nothing.
//
// The figure cannot come from the file's tags either: the Community "Check
// Video Bitrate" plugin reads MediaInfo, which takes the Matroska BPS tag, and
// a stream ffmpeg re-encoded keeps the BPS of its source. So the sizes of the
// stream's packets are summed with ffprobe, which demuxes the whole file
// (no decoding). The flow only asks this of files already above the threshold
// on their overall bitrate, a cheap figure that can only overstate the video.

const IMAGE_CODECS = ['mjpeg', 'png', 'bmp', 'gif', 'webp'];

const details = () => ({
  name: 'Check Video Stream Bitrate',
  description: 'Measures the bitrate of the primary video stream from its packet sizes (ffprobe), '
    + 'ignoring audio, subtitles and the stream\'s tags, and compares it with a maximum.',
  style: { borderColor: 'orange' },
  tags: 'video',
  isStartPlugin: false,
  pType: '',
  requiresVersion: '2.11.01',
  sidebarPosition: -1,
  icon: 'faQuestion',
  inputs: [
    { label: 'Maximum (Mbit/s)', name: 'maxMbps', type: 'number', defaultValue: '20', inputUI: { type: 'text' }, tooltip: 'Highest video bitrate kept as it is' },
  ],
  outputs: [
    { number: 1, tooltip: 'Video bitrate at or under the maximum' },
    { number: 2, tooltip: 'Video bitrate above the maximum' },
  ],
});
exports.details = details;

// Tdarr hands plugins the path of its ffmpeg only; its ffprobe ships beside
// it under the matching name (tdarr-ffmpeg / tdarr-ffprobe in the node image).
const ffprobeBeside = (ffmpegPath) => {
  const probe = String(ffmpegPath || '').replace(/ffmpeg(\.exe)?$/i, 'ffprobe$1');
  if (!ffmpegPath || probe === ffmpegPath) {
    throw new Error(`Cannot derive an ffprobe path from the ffmpeg path "${ffmpegPath}"`);
  }
  return probe;
};
exports.ffprobeBeside = ffprobeBeside;

// Sums the packet sizes of one stream, streaming ffprobe's output so that a
// two-hour film (some 200,000 packets) is never held in memory.
const measureStreamBytes = (ffprobe, file, index, spawn = require('child_process').spawn) => new Promise((resolve, reject) => {
  const child = spawn(ffprobe, ['-v', 'error', '-select_streams', String(index),
    '-show_entries', 'packet=size', '-of', 'csv=p=0', file]);
  let total = 0;
  let packets = 0;
  let rest = '';
  let stderr = '';
  child.stdout.on('data', (chunk) => {
    const lines = (rest + chunk.toString()).split('\n');
    rest = lines.pop();
    lines.forEach((line) => {
      const size = Number(line.trim());
      if (line.trim() !== '' && Number.isFinite(size)) {
        total += size;
        packets += 1;
      }
    });
  });
  child.stderr.on('data', (chunk) => { stderr = (stderr + chunk.toString()).slice(-2000); });
  child.on('error', reject);
  child.on('close', (code) => {
    const last = Number(rest.trim());
    if (rest.trim() !== '' && Number.isFinite(last)) {
      total += last;
      packets += 1;
    }
    if (code !== 0) {
      reject(new Error(`ffprobe exited with code ${code}: ${stderr.trim()}`));
    } else if (packets === 0) {
      reject(new Error(`ffprobe returned no packet for stream ${index}`));
    } else {
      resolve({ bytes: total, packets });
    }
  });
});
exports.measureStreamBytes = measureStreamBytes;

const isPrimaryVideoCandidate = (s) => s.codec_type === 'video'
  && !IMAGE_CODECS.includes(s.codec_name)
  && Number((s.disposition || {}).attached_pic) !== 1;

const plugin = async (args) => {
  const lib = require('../../../../../methods/lib')();
  args.inputs = lib.loadDefaultValues(args.inputs, details);
  const probe = args.inputFileObj.ffProbeData || {};
  const video = (probe.streams || []).find(isPrimaryVideoCandidate);
  if (!video) throw new Error('No video stream to measure');
  const duration = Number((probe.format || {}).duration);
  if (!(duration > 0)) throw new Error(`Unusable file duration: ${(probe.format || {}).duration}`);
  const maxMbps = Number(args.inputs.maxMbps);
  if (!(maxMbps > 0)) throw new Error(`Invalid maximum: ${args.inputs.maxMbps}`);

  const { bytes, packets } = await measureStreamBytes(ffprobeBeside(args.ffmpegPath), args.inputFileObj._id, video.index);
  const mbps = (bytes * 8) / duration / 1e6;
  const within = mbps <= maxMbps;
  args.jobLog(`Video stream ${video.index} (${video.codec_name}): ${packets} packets, ${bytes} bytes over `
    + `${duration.toFixed(1)} s = ${mbps.toFixed(2)} Mbit/s, ${within ? 'within' : 'above'} ${maxMbps} Mbit/s`);
  return { outputFileObj: args.inputFileObj, outputNumber: within ? 1 : 2, variables: args.variables };
};
exports.plugin = plugin;
