import { expect, mock, test } from 'claude-code/testing'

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

const snapshot = (waiting: unknown[], at = 990) => () => ({ value: JSON.stringify({ schema: 1, at, waiting }) })
const missing = () => {
  throw new Error('нет чтения')
}

const TOUCH = { kind: 'touchid', id: '1', text: 'PR #1 готов к слиянию', where: 'окно Touch ID' }
const PERM = { kind: 'perm', id: '2', text: 'Запись в папку', where: 'окно Зевса' }
const SESSION = { kind: 'session', id: '3', text: 'Окно ждёт ответа', where: 'demo' }
const ASK = { kind: 'ask', id: 'demo-0001', text: 'Какой вариант?', where: 'окно Зевса или доска' }
const DO = { kind: 'do', id: 'demo-0002', text: 'Нажать кнопку', where: 'окно Зевса или доска' }

/** Движок под плагином: панели открываются и закрываются по-настоящему, чтения снимка считаются. */
const engine = async ($: any, on: any, body: () => any, isThere = true) => {
  const seen = { panes: [] as any[], opened: [] as any[], reads: 0, asked: 0 }
  const clock = mock.clock(on, { now: 1_000_000 })
  on('command.register', () => ({ value: { command: 'waiting' } }))
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('env.get', () => ({ value: '/h' }))
  on('fs.exists', () => ({ value: isThere }))
  on('fs.read', () => {
    seen.reads += 1

    return body()
  })
  on('ui.open', (_: any, e: any) => {
    seen.opened.push(e)
    seen.panes = [{ id: e.id, title: e.title, isShown: true, isFocused: false, isPlaced: true }]

    return { value: { isPlaced: true } }
  })
  on('ui.panes', () => {
    seen.asked += 1

    return { value: seen.panes }
  })
  on('ui.close', (_: any, e: any) => {
    seen.panes = seen.panes.filter(pane => pane.id !== e.id)

    return { value: undefined }
  })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  return { seen, clock }
}

const waiting = ($: any) => $.command.run({ command: 'waiting', args: '' })
const mount = ($: any, surface = 'terminal') => $.ui.mount({ ...PANE, surface })

test('на старте сессии и со временем панель не открывается, снимок не читается', async ($, on) => {
  const { seen, clock } = await engine($, on, snapshot([TOUCH]))
  await clock.advance(10 * 60_000)
  // перезагрузка модуля поднимает session.start ещё раз
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.advance(10 * 60_000)
  expect(seen.opened).toHaveLength(0)
  expect(seen.reads).toBe(0)
})

test('сразу видно только срочное, вопросы — под кнопкой, на каждой поверхности', async ($, on) => {
  await engine($, on, snapshot([TOUCH, PERM, SESSION, ASK, DO]))
  await waiting($)
  for (const surface of ['terminal', 'desktop', 'vscode', 'mobile']) {
    const ui = await mount($, surface)
    expect(await ui.find({ type: 'Text', text: 'Ждут вас: 3' })).toBeDefined()
    expect((await ui.find({ type: 'Text', text: /PR #1/ }))?.text).toContain('Touch ID: PR #1')
    expect(await ui.find({ type: 'Text', text: /Разрешение: / })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /Окно: / })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /demo-000/ })).toBeUndefined()
    expect((await ui.find({ key: 'cards' }))?.text).toBe('Вопросы по задачам: 2 — показать')
    await ui.unmount()
  }
})

test('кнопка раскрывает и сворачивает вопросы, новое открытие — снова свёрнуто', async ($, on) => {
  await engine($, on, snapshot([TOUCH, ASK, DO]))
  await waiting($)
  const ui = await mount($)
  await ui.press({ key: 'cards' })
  expect((await ui.find({ type: 'Text', text: /вариант/ }))?.text).toContain('Вопрос: demo-0001 · Какой вариант?')
  expect(await ui.find({ type: 'Text', text: /окно Зевса/ })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: 'Ждут вас: 1' })).toBeDefined()
  expect((await ui.find({ key: 'cards' }))?.text).toBe('Вопросы по задачам: 2 — скрыть')
  await ui.press({ key: 'cards' })
  expect(await ui.find({ type: 'Text', text: /вариант/ })).toBeUndefined()

  await ui.press({ key: 'cards' })
  await waiting($)
  await waiting($)
  expect(await ui.find({ type: 'Text', text: /вариант/ })).toBeUndefined()
  await ui.unmount()
})

test('срочного нет — так и сказано, вопросы остаются под кнопкой', async ($, on) => {
  await engine($, on, snapshot([ASK]))
  await waiting($)
  const ui = await mount($)
  expect(await ui.find({ type: 'Text', text: 'Срочного нет' })).toBeDefined()
  expect(await ui.find({ key: 'cards' })).toBeDefined()
  await ui.unmount()
})

test('список целиком в одной прокручиваемой части, заголовок и кнопки вне её', async ($, on) => {
  const many = Array.from({ length: 78 }, (_, n) => ({ ...TOUCH, text: `строка-${n}.` }))
  await engine($, on, snapshot([...many, ASK]))
  await waiting($)
  const ui = await mount($)
  const scrolls = (await ui.findAll({ type: 'Box' })).filter((box: any) => box.props.overflowY === 'scroll')
  expect(scrolls).toHaveLength(1)
  expect(scrolls[0].children).toHaveLength(78)
  const inside = JSON.stringify(scrolls[0])
  expect(inside).toContain('строка-77.')
  expect(inside).not.toContain('Закрыть')
  expect(inside).not.toContain('Ждут вас')
  expect(await ui.find({ type: 'Text', text: /и ещё/ })).toBeUndefined()
  await ui.unmount()
})

test('кнопка «Закрыть» закрывает панель и останавливает чтение снимка', async ($, on) => {
  const { seen, clock } = await engine($, on, snapshot([TOUCH]))
  await waiting($)
  expect(seen.opened).toHaveLength(1)
  expect(seen.opened[0].closeOnEscape).toBe(true)
  await clock.advance(60_000)
  expect(seen.reads).toBe(2)

  const ui = await mount($)
  expect((await ui.find({ key: 'close' }))?.text).toBe('Закрыть')
  await ui.press({ key: 'close' })
  expect(seen.panes).toHaveLength(0)
  const asked = seen.asked
  await clock.advance(10 * 60_000)
  expect(seen.reads).toBe(2)
  expect(seen.asked).toBe(asked)
  expect(seen.opened).toHaveLength(1)
  await ui.unmount()
})

// Крестик набор тестов нажать не умеет: то же событие ui.close поднимает соседний плагин
const CROSS = {
  name: 'cross',
  register(on: any) {
    on('command.run', { command: 'cross' }, async ($: any) => {
      await $.ui.close({ id: 'pantheon-waiting' })

      return { text: '' }
    })
  },
}

test('закрытие извне (крестик, Esc) доходит до движка, чтение снимка стоит', { plugins: [CROSS] }, async ($, on) => {
  const { seen, clock } = await engine($, on, snapshot([TOUCH]))
  await waiting($)
  await ($ as any).command.run({ command: 'cross', args: '' })
  expect(seen.panes).toHaveLength(0)
  const asked = seen.asked
  await clock.advance(10 * 60_000)
  expect(seen.reads).toBe(1)
  // таймер снят самим событием, а не первой проверкой «открыта ли»
  expect(seen.asked).toBe(asked)
  expect(seen.opened).toHaveLength(1)
})

test('панель исчезла без события — чтение снимка тоже стоит', async ($, on) => {
  const { seen, clock } = await engine($, on, snapshot([TOUCH]))
  await waiting($)
  seen.panes = []
  await clock.advance(10 * 60_000)
  expect(seen.reads).toBe(1)
  expect(seen.asked).toBe(2)
  expect(seen.opened).toHaveLength(1)
})

test('повторная команда закрывает, третья открывает с одним таймером', async ($, on) => {
  const { seen, clock } = await engine($, on, snapshot([TOUCH]))
  await waiting($)
  const again = await waiting($)
  expect(again.text).toContain('закрыта')
  expect(seen.panes).toHaveLength(0)
  expect(seen.opened).toHaveLength(1)
  const asked = seen.asked
  await clock.advance(10 * 60_000)
  expect(seen.asked).toBe(asked)

  await waiting($)
  expect(seen.panes).toHaveLength(1)
  expect(seen.reads).toBe(2)
  await clock.advance(60_000)
  expect(seen.reads).toBe(3)
})

test('снимка нет и снимок не прочитан — разные слова', async ($, on) => {
  await engine($, on, missing, false)
  await waiting($)
  const ui = await mount($)
  expect((await ui.find({ type: 'Text' }))?.text).toContain('Снимка нет')
  await ui.unmount()
})

for (const [name, body] of [
  ['повреждён', () => ({ value: '{"schema":1,"wait' })],
  ['недоступен или слишком большой', missing],
] as const) {
  test(`снимок ${name} — «Снимок не прочитан»`, async ($, on) => {
    await engine($, on, body)
    await waiting($)
    const ui = await mount($)
    expect((await ui.find({ type: 'Text' }))?.text).toContain('Снимок не прочитан')
    await ui.unmount()
  })
}

test('чужая схема не показывается', async ($, on) => {
  await engine($, on, () => ({ value: '{"schema":2,"waiting":[]}' }))
  await waiting($)
  const ui = await mount($)
  expect((await ui.find({ type: 'Text' }))?.text).toContain('Формат снимка')
  await ui.unmount()
})

test('неизвестный вид записи не роняет панель', async ($, on) => {
  await engine($, on, snapshot([TOUCH, { kind: 'constructor', id: '9', text: 'странное' }]))
  await waiting($)
  const ui = await mount($)
  await ui.press({ key: 'cards' })
  expect((await ui.find({ type: 'Text', text: /странное/ }))?.text).toContain('constructor: странное')
  await ui.unmount()
})
