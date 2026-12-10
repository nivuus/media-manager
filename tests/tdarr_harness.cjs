// Shared harness for the Local Tdarr flow plugin tests: loads a plugin as
// Tdarr would (with its runtime `methods/lib` stubbed) and runs it on an
// ffmpegCommand built the way ffmpegCommandStart builds one.
const Module = require('node:module');
const path = require('node:path');

const PLUGINS = path.join(__dirname, '..', 'stack', 'tdarr', 'server', 'Tdarr', 'Plugins',
  'FlowPlugins', 'LocalFlowPlugins');

// Tdarr injects `methods/lib` at runtime; the plugins only use loadDefaultValues.
const realResolve = Module._resolveFilename;
Module._resolveFilename = function resolve(request, ...rest) {
  if (request.endsWith('/methods/lib')) return 'tdarr-methods-lib';
  return realResolve.call(this, request, ...rest);
};
require.cache['tdarr-methods-lib'] = {
  id: 'tdarr-methods-lib', filename: 'tdarr-methods-lib', loaded: true,
  exports: () => ({
    loadDefaultValues: (inputs, details) => Object.fromEntries(
      details().inputs.map((i) => [i.name, (inputs || {})[i.name] ?? i.defaultValue])),
  }),
};

const load = (relative) => require(path.join(PLUGINS, relative, 'index.js'));

const video = (index, extra = {}) => ({ index, codec_type: 'video', codec_name: 'hevc', width: 3840, height: 2160, ...extra });
const audio = (index, lang, codec, channels, extra = {}) => ({
  index, codec_type: 'audio', codec_name: codec, channels, sample_rate: '48000',
  tags: lang ? { language: lang, ...(extra.tags || {}) } : (extra.tags || undefined),
  disposition: { default: 0, comment: 0, ...(extra.disposition || {}) },
});
const sub = (index, lang) => ({ index, codec_type: 'subtitle', codec_name: 'subrip', tags: { language: lang }, disposition: { default: 0 } });

// Mirrors ffmpegCommandStart: every probed stream becomes a mapped copy.
const run = (plugin, probed, shouldProcess = false) => {
  const logs = [];
  const args = {
    inputs: {},
    inputFileObj: { _id: '/media/x.mkv' },
    jobLog: (m) => logs.push(m),
    variables: {
      ffmpegCommand: {
        init: true,
        shouldProcess,
        streams: probed.map((s) => ({ ...s, removed: false, mapArgs: ['-map', `0:${s.index}`], inputArgs: [], outputArgs: [] })),
      },
    },
  };
  const result = plugin.plugin(args);
  return { result, streams: args.variables.ffmpegCommand.streams, command: args.variables.ffmpegCommand, logs };
};
const live = (streams) => streams.filter((s) => !s.removed);
const audioOut = (streams) => live(streams).filter((s) => s.codec_type === 'audio');
const arg = (stream, name) => stream.outputArgs[stream.outputArgs.indexOf(`${name}:{outputIndex}`) + 1];
const added = (streams) => streams.filter((s) => s.mapArgs[1] !== `0:${s.index}`);
const isDefaultAfter = (s) => {
  const d = arg(s, '-disposition');
  if (d === '+default') return true;
  if (d === '-default') return false;
  return Number((s.disposition || {}).default) === 1;
};

module.exports = {
  load, video, audio, sub, run, live, audioOut, arg, added, isDefaultAfter,
};
