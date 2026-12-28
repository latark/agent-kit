import { expect, test } from 'claude-code/testing'

const PANE = {
  plugin: 'pantheon',
  component: 'Pane',
  requestId: 'pantheon-waiting',
  props: {
    title: 'Ждут вас',
    isFocused: false,
    bodyColumns: 40,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 20 },
    view: {},
  },
} as const

const start = async ($: any, on: any, body: () => any) => {
  on('command.register', () => ({ value: { command: 'waiting' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('env.get', () => ({ value: '/h' }))
  on('clock.now', () => ({ value: 1_000_000 }))
  on('clock.every', () => ({ value: undefined }))
  on('fs.read', body)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  await $.command.run({ command: 'waiting', args: '' })

  return $.ui.mount({ ...PANE, surface: 'terminal' })
}

test('показывает список из снимка', async ($, on) => {
  const ui = await start($, on, () => ({
    value: JSON.stringify({
      schema: 1,
      at: 990,
      waiting: [{ kind: 'touchid', id: '1', text: 'PR #1 готов к слиянию', where: 'окно Touch ID' }],
    }),
  }))
  expect((await ui.find({ type: 'Text', text: /PR #1/ }))?.text).toContain('Touch ID: PR #1')
  await ui.unmount()
})

test('у карточки номер вместо места', async ($, on) => {
  const waiting = [{ kind: 'ask', id: 'metis-0001', text: 'Какой вариант?', where: 'окно Зевса или доска' }]
  const ui = await start($, on, () => ({ value: JSON.stringify({ schema: 1, at: 990, waiting }) }))
  expect((await ui.find({ type: 'Text', text: /вариант/ }))?.text).toContain('Вопрос: metis-0001 · Какой вариант?')
  expect(await ui.find({ type: 'Text', text: /окно Зевса/ })).toBeUndefined()
  await ui.unmount()
})

test('чужая схема не показывается', async ($, on) => {
  const ui = await start($, on, () => ({ value: '{"schema":2,"waiting":[]}' }))
  expect((await ui.find({ type: 'Text' }))?.text).toContain('Формат снимка')
  await ui.unmount()
})
