import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { EventOf } from '../src/core/events.ts';
import { collect, createHarness } from './helpers/harness.ts';

test('模型的思考內容會即時送出並記錄，但不會再送回給模型', async () => {
  const h = await createHarness([
    { reasoning: '使用者問鮑率，先查知識庫。', toolCalls: [{ id: 'c1', name: 'list_dir', arguments: {} }] },
    { reasoning: '查到了，可以回答。', text: '答案' },
  ]);
  try {
    const runner = h.agent.createSession('x');
    const seen = collect(runner);
    runner.sendMessage('x');
    await runner.whenSettled();

    const deltas = seen.filter((e) => e.type === 'reasoning.delta').map((e) => (e as any).text).join('');
    assert.equal(deltas, '使用者問鮑率，先查知識庫。查到了，可以回答。');
    const messages = runner.store.events.filter((e) => e.type === 'assistant.message') as EventOf<'assistant.message'>[];
    assert.deepEqual(messages.map((m) => m.reasoning), ['使用者問鮑率，先查知識庫。', '查到了，可以回答。']);
    assert.equal(messages[1].text, '答案');

    const second = JSON.stringify(h.fake.requests[1].body.messages);
    assert.ok(!second.includes('先查知識庫'), '思考內容只給人看，不放回對話送給模型');
  } finally {
    await h.cleanup();
  }
});

test('端點沒有提供思考內容時，事件裡不會多出欄位', async () => {
  const h = await createHarness([{ text: '答案' }]);
  try {
    const runner = h.agent.createSession('x');
    runner.sendMessage('x');
    await runner.whenSettled();
    const message = runner.store.events.find((e) => e.type === 'assistant.message') as EventOf<'assistant.message'>;
    assert.ok(!('reasoning' in message));
  } finally {
    await h.cleanup();
  }
});
