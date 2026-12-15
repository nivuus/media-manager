"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.plugin = exports.accessoryKind = exports.details = void 0;

// Marks audio description and commentary tracks that carry no disposition flag,
// so that the plugins after it (keepAudioLanguages, ensureStereoPerLanguage)
// treat them as accessory tracks and never take one for a main mix.
//
// Those plugins recognise accessory tracks by their disposition flags only. In
// December 2026, 682 of the 992 library tracks titled as audio description had
// no flag: a policy keeping "the best main track per language" would have kept
// an audio description instead of the film's mix, or dropped one the owner
// wants kept. Titles are the only trace such releases leave.
//
// The title patterns are inputs, not code, and the plugin can only ever add a
// flag: a false match keeps one more track, it never removes one. Flags are set
// on the in-memory ffmpegCommand only; nothing is written to the file.

const details = () => ({
  name: 'Flag Accessory Audio',
  description: 'Treats unflagged audio description and commentary tracks as accessory tracks, '
    + 'recognised by their title, for the audio plugins that follow.',
  style: { borderColor: '#6efefc' },
  tags: 'audio',
  isStartPlugin: false,
  pType: '',
  requiresVersion: '2.11.01',
  sidebarPosition: -1,
  icon: '',
  inputs: [
    {
      label: 'Audio description titles', name: 'descriptionTitles', type: 'string',
      defaultValue: '\\bAD\\b|descri|audio.?desc', inputUI: { type: 'text' },
      tooltip: 'Case-insensitive regular expression on the track title',
    },
    {
      label: 'Commentary titles', name: 'commentaryTitles', type: 'string',
      defaultValue: 'comment|kommentar', inputUI: { type: 'text' },
      tooltip: 'Case-insensitive regular expression on the track title',
    },
  ],
  outputs: [{ number: 1, tooltip: 'Continue' }],
});
exports.details = details;

const flag = (stream, name) => Number((stream.disposition || {})[name]) === 1;
const title = (stream) => ((stream.tags || {}).title || '');

// Pure, exported for tests: the disposition a track should gain, or null.
const accessoryKind = (stream, descriptionRe, commentaryRe) => {
  if (stream.codec_type !== 'audio' || stream.removed) return null;
  if (flag(stream, 'visual_impaired') || flag(stream, 'descriptions') || flag(stream, 'comment')) return null;
  if (descriptionRe.test(title(stream))) return 'visual_impaired';
  if (commentaryRe.test(title(stream))) return 'comment';
  return null;
};
exports.accessoryKind = accessoryKind;

const plugin = (args) => {
  const lib = require('../../../../../methods/lib')();
  args.inputs = lib.loadDefaultValues(args.inputs, details);
  const command = args.variables.ffmpegCommand;
  if (!command || !command.init) {
    throw new Error('flagAccessoryAudio must run after "Begin Command" (ffmpegCommandStart)');
  }
  const descriptionRe = new RegExp(String(args.inputs.descriptionTitles), 'i');
  const commentaryRe = new RegExp(String(args.inputs.commentaryTitles), 'i');
  command.streams.forEach((stream) => {
    const kind = accessoryKind(stream, descriptionRe, commentaryRe);
    if (!kind) return;
    stream.disposition = Object.assign({}, stream.disposition, { [kind]: 1 });
    args.jobLog(`Treating stream ${stream.index} ("${title(stream)}") as ${kind === 'comment' ? 'commentary' : 'audio description'}`);
  });
  return { outputFileObj: args.inputFileObj, outputNumber: 1, variables: args.variables };
};
exports.plugin = plugin;
