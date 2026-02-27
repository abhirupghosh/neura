#!/usr/bin/env node
/**
 * Codex SDK bridge — reads JSONL from stdin, spawns Codex, streams JSONL events to stdout.
 * Events: tool_call, tool_result, commit, completion, error
 */
const readline = require('readline');

// JSONL output helper
function emit(type, data) {
  process.stdout.write(JSON.stringify({ type, ...data }) + '\n');
}

// Read JSONL commands from stdin
const rl = readline.createInterface({ input: process.stdin });

rl.on('line', async (line) => {
  try {
    const msg = JSON.parse(line);
    if (msg.type === 'start') {
      emit('status', { status: 'running', session_id: msg.session_id || 'unknown' });
      // Placeholder: real Codex SDK integration would go here
      // const { Thread } = require('@openai/codex-sdk');
      // const thread = new Thread({ model: 'codex', ... });
      emit('completion', {
        session_id: msg.session_id || 'unknown',
        output: 'Codex bridge placeholder — SDK integration pending',
        commits: [],
        files_changed: [],
      });
    } else if (msg.type === 'followup') {
      emit('completion', {
        session_id: msg.session_id || 'unknown',
        output: 'Follow-up processed',
        commits: [],
        files_changed: [],
      });
    } else if (msg.type === 'stop') {
      emit('status', { status: 'stopped', session_id: msg.session_id || 'unknown' });
      process.exit(0);
    }
  } catch (err) {
    emit('error', { message: err.message });
  }
});

// Graceful shutdown
process.on('SIGTERM', () => {
  emit('status', { status: 'stopped' });
  process.exit(0);
});

process.on('SIGINT', () => {
  emit('status', { status: 'stopped' });
  process.exit(0);
});
