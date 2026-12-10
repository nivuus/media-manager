"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.plugin = exports.details = exports.staleStatisticsKeys = void 0;

// Removes the Matroska statistics tags a re-encoded stream would inherit.
//
// mkvmerge writes per-track statistics (BPS, NUMBER_OF_BYTES,
// NUMBER_OF_FRAMES, _STATISTICS_*) as ordinary tags. ffmpeg copies a source
// stream's tags onto every output stream mapped from it, and its Matroska
// muxer writes them back as they are: a stream ffmpeg re-encodes keeps the
// figures of the stream it came from. Seen in the library: an added AAC
// stereo track claiming the 4.2 Mbit/s of the TrueHD track it was downmixed
// from, an NVENC video claiming the 24.7 Mbit/s of its source while it holds
// about 2. MediaInfo, Plex and the Community "Check Video Bitrate" plugin all
// read those tags.
//
// A copied stream keeps its tags: its packets are the same, so its figures
// are still true. Only a stream whose output arguments set a codec other than
// copy loses them; an empty -metadata value deletes the key.
//
// DURATION is left out: ffmpeg's Matroska muxer never copies it and writes
// its own.

const STATISTICS_KEYS = ['BPS', 'NUMBER_OF_BYTES', 'NUMBER_OF_FRAMES',
  '_STATISTICS_TAGS', '_STATISTICS_WRITING_APP', '_STATISTICS_WRITING_DATE_UTC'];

const details = () => ({
  name: 'Clear Stale Statistics Tags',
  description: 'Deletes the Matroska statistics tags (BPS, NUMBER_OF_BYTES, ...) a re-encoded stream '
    + 'would inherit from its source. Copied streams keep theirs.',
  style: { borderColor: '#6efe6e' },
  tags: 'video,audio',
  isStartPlugin: false,
  pType: '',
  requiresVersion: '2.11.01',
  sidebarPosition: -1,
  icon: '',
  inputs: [],
  outputs: [{ number: 1, tooltip: 'Continue to next plugin' }],
});
exports.details = details;

// Tag keys may carry a language suffix ("BPS-eng"): ffmpeg names a Matroska
// tag with a TagLanguage that way.
const staleStatisticsKeys = (tags) => Object.keys(tags || {})
  .filter((key) => STATISTICS_KEYS.includes(key.split('-')[0].toUpperCase()));
exports.staleStatisticsKeys = staleStatisticsKeys;

const CODEC_ARG = /^-(c|codec)(:|$)|^-[vasd]codec(:|$)/;
const encodedCodec = (outputArgs) => {
  const at = outputArgs.findIndex((arg) => CODEC_ARG.test(arg));
  return at === -1 ? null : outputArgs[at + 1];
};

const plugin = (args) => {
  const lib = require('../../../../../methods/lib')();
  args.inputs = lib.loadDefaultValues(args.inputs, details);
  const command = args.variables.ffmpegCommand;
  if (!command || !command.init) {
    throw new Error('clearStaleStatisticsTags must run after "Begin Command" (ffmpegCommandStart)');
  }
  command.streams.forEach((stream) => {
    if (stream.removed) return;
    const codec = encodedCodec(stream.outputArgs);
    if (!codec || codec === 'copy') return;
    const keys = staleStatisticsKeys(stream.tags);
    if (keys.length === 0) return;
    args.jobLog(`Clearing ${keys.length} inherited statistics tag(s) on re-encoded stream ${stream.index} (${codec})`);
    keys.forEach((key) => stream.outputArgs.push('-metadata:s:{outputIndex}', `${key}=`));
  });
  return { outputFileObj: args.inputFileObj, outputNumber: 1, variables: args.variables };
};
exports.plugin = plugin;
