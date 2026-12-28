import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { View, WaitingItem } from '../types'

// Панель «Ждут вас» (/waiting): только показывает снимок Пантеона STATE/snapshot.json (metis-1705, lib/snapshot.py).
// До первого /waiting снимок не читается: в окнах, где панель не нужна, она ничего не стоит.
// Ни команд, ни ответов: согласие — в окне Зевса или Touch ID.
const PANE = 'pantheon-waiting'
const TITLE = 'Ждут вас'
const SCHEMA = 1
const EVERY_MS = 60_000
const STALE_S = 1800

const EMPTY: View = { at: 0, now: 0, items: [], problem: 'Снимок ещё не прочитан.' }
const view = atom({ plugin: 'pantheon', key: 'waiting' } as const, EMPTY, {
  shape: 'view-1',
})

const MARK: Record<string, string> = {
  touchid: 'Touch ID',
  perm: 'Разрешение',
  session: 'Окно',
  ask: 'Вопрос',
  do: 'Сделать',
}

function parse(text: string, now: number): View {
  const data = JSON.parse(text)
  if (data?.schema !== SCHEMA || !Array.isArray(data.waiting)) {
    return { ...EMPTY, now, problem: 'Формат снимка не подходит этой панели.' }
  }
  const items: WaitingItem[] = data.waiting
    .filter((one: any) => one && typeof one.text === 'string')
    .map((one: any) => {
      const kind = String(one.kind ?? '')
      const isCard = kind === 'ask' || kind === 'do'

      // у карточек место одно и то же (окно Зевса или доска) — вместо него номер
      return {
        kind,
        text: ((isCard ? `${one.id} · ` : '') + one.text).slice(0, 200),
        where: !isCard && typeof one.where === 'string' ? one.where.slice(0, 80) : '',
      }
    })

  return { at: Number(data.at) || 0, now, items, problem: '' }
}

/** Сколько строк списка влезает в rows строк экрана шириной columns; хотя бы одна. */
function fitting(items: WaitingItem[], rows: number, columns: number): number {
  let left = rows
  let count = 0
  for (const one of items) {
    left -= Math.ceil((one.text.length + 14) / Math.max(10, columns - 4)) + (one.where === '' ? 0 : 1)
    if (left < 0) break
    count += 1
  }

  return Math.max(1, count)
}

export const register: Register = on => {
  let isTicking = false

  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: 'waiting',
      description: 'Панель «Ждут вас»: что в Пантеоне ждёт вашего ответа',
    })

    return next(e)
  })

  on('command.run', { command: 'waiting' }, async $ => {
    const refresh = async () => {
      const now = Math.round((await $.clock.now()) / 1000)
      let got: View
      try {
        const home = (await $.env.get('HOME')) ?? ''
        const text = await $.fs.read(`${home}/.local/state/pantheon/snapshot.json`)
        got = parse(text, now)
      } catch {
        got = { ...EMPTY, now, problem: 'Снимка нет: плановый проход его ещё не записал.' }
      }
      await update($, view, () => got)
    }

    await refresh()
    if (!isTicking) {
      isTicking = true
      $.clock.every(EVERY_MS, () => void refresh())
    }
    const opened = await $.ui.open({ id: PANE, title: TITLE })

    return { text: opened.isPlaced ? 'Панель «Ждут вас» открыта.' : 'Панель открыта, но для неё мало места: расширьте окно.' }
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text } = $.ui.resolve(e)
    const { at, now, items, problem } = await read($, view)
    const age = at ? now - at : 0
    const room = fitting(items, (e.viewport?.rows ?? 24) - 9, e.props.bodyColumns ?? 40)

    return (
      <Box flexDirection="column">
        {problem !== '' && <Text dimColor>{problem}</Text>}
        {problem === '' && <Text bold>{items.length === 0 ? 'Ничего не ждёт.' : `Ждут вас: ${items.length}`}</Text>}
        {age > STALE_S && <Text color="warning">Данные устарели: {Math.round(age / 60)} мин назад</Text>}
        {items.slice(0, room).map(one => (
          <Box flexDirection="column">
            <Text>
              · {MARK[one.kind] ?? one.kind}: {one.text}
            </Text>
            {one.where !== '' && <Text dimColor>  {one.where}</Text>}
          </Box>
        ))}
        {items.length > room && <Text dimColor>и ещё {items.length - room}</Text>}
      </Box>
    )
  })
}
