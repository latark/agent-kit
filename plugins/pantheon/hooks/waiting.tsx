import { atom, read, update } from 'claude-code'
import type { Register, Timer } from 'claude-code'

import type { View, WaitingItem } from '../types'

// Панель «Ждут вас» (/waiting): только показывает снимок Пантеона STATE/snapshot.json (metis-1705, lib/snapshot.py).
// Открывает её только команда /waiting, сама панель не открывается никогда (metis-1708): session.start приходит и при
// перезагрузке модуля, и открытие оттуда возвращало бы закрытую панель. Снимок читается, только пока она открыта.
// Ни команд, ни ответов: согласие — в окне Зевса или Touch ID.
const PANE = 'pantheon-waiting'
const TITLE = 'Ждут вас'
const SCHEMA = 1
const EVERY_MS = 60_000
const STALE_S = 1800
// ответ текстом, когда панель не нарисована: сколько записей и сколько знаков записи
const SHOWN_AS_TEXT = 5
const TEXT_CUT = 120
// срочное видно сразу, остальное (вопросы по задачам и виды, которых панель не знает) свёрнуто
const URGENT = ['touchid', 'perm', 'session']

const EMPTY: View = { at: 0, now: 0, items: [], problem: 'Снимок ещё не прочитан.' }
const view = atom({ plugin: 'pantheon', key: 'waiting' } as const, EMPTY, {
  shape: 'view-1',
})
const isExpanded = atom({ plugin: 'pantheon', key: 'waitingCards' } as const, false, {
  shape: 'cards-1',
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

// панель не нарисована (чат Orca, нет места): тот же список коротким текстом, срочное первым
function asText({ at, now, items, problem }: View): string {
  if (problem !== '') return problem
  const age = at ? now - at : 0
  const sorted = [...items].sort((a, b) => Number(!URGENT.includes(a.kind)) - Number(!URGENT.includes(b.kind)))
  const lines = sorted.slice(0, SHOWN_AS_TEXT).map(one => {
    const mark = Object.hasOwn(MARK, one.kind) ? MARK[one.kind] : one.kind
    const text = one.text.length > TEXT_CUT ? `${one.text.slice(0, TEXT_CUT)}…` : one.text

    return `· ${mark}: ${text}${one.where === '' ? '' : ` (${one.where})`}`
  })

  return [
    items.length === 0 ? 'Вас ничего не ждёт.' : `Ждут вас: ${items.length}`,
    ...(age > STALE_S ? [`Данные устарели: ${Math.round(age / 60)} мин назад`] : []),
    ...lines,
    ...(items.length > SHOWN_AS_TEXT
      ? [
          `Ещё ${items.length - SHOWN_AS_TEXT}. Весь список: /waiting в широком окне терминала или команда pantheon snapshot --json.`,
        ]
      : []),
  ].join('\n')
}

export const register: Register = on => {
  let timer: Timer | undefined

  const stop = () => {
    timer?.cancel()
    timer = undefined
  }

  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: 'waiting',
      description: 'Панель «Ждут вас»: что в Пантеоне ждёт вашего ответа; повтор закрывает её',
    })

    return next(e)
  })

  on('command.run', { command: 'waiting' }, async $ => {
    const isOpen = async () => (await $.ui.panes()).some(pane => pane.id === PANE)

    const refresh = async () => {
      const now = Math.round((await $.clock.now()) / 1000)
      const home = (await $.env.get('HOME')) ?? ''
      const path = `${home}/.local/state/pantheon/snapshot.json`
      let got: View
      try {
        got = parse(await $.fs.read(path), now)
      } catch {
        // нет файла — одно, а повреждён, закрыт от чтения или больше предела чтения — другое
        const isThere = await $.fs.exists(path).catch(() => true)
        got = {
          ...EMPTY,
          now,
          problem: isThere
            ? 'Снимок не прочитан: файл повреждён, недоступен или слишком большой.'
            : 'Снимка нет: плановый проход его ещё не записал.',
        }
      }
      await update($, view, () => got)
    }

    if (await isOpen()) {
      stop()
      await $.ui.close({ id: PANE })

      return { text: 'Панель «Ждут вас» закрыта.' }
    }

    await update($, isExpanded, () => false)
    await refresh()
    // focus не просить: на панели с фокусом чат Orca обрывает сессию («waiting for input»)
    const opened = await $.ui.open({ id: PANE, title: TITLE, closeOnEscape: true })
    stop()
    if (!opened.isPlaced) {
      // ждущую без места панель убираем: иначе повторная команда «закрывала» бы невидимое вместо ответа
      await $.ui.close({ id: PANE })

      return { text: asText(await read($, view)) }
    }
    timer = $.clock.every(EVERY_MS, async () => {
      // движок убирает панель и без ui.close для нас (сбой отрисовки): нет панели — нет и чтений
      if (await isOpen()) await refresh()
      else stop()
    })

    return { text: 'Панель «Ждут вас» открыта.' }
  })

  // крестик и Esc; своё $.ui.close сюда не приходит, поэтому там stop() рядом.
  // next(e) обязателен: без него панель осталась бы открытой
  on('ui.close', { id: PANE }, async ($, e, next) => {
    stop()

    return next(e)
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Button, Text } = $.ui.resolve(e)
    const { at, now, items, problem } = await read($, view)
    const areCardsShown = await read($, isExpanded)
    const age = at ? now - at : 0
    const urgent = items.filter(one => URGENT.includes(one.kind))
    const cards = items.filter(one => !URGENT.includes(one.kind))
    const close = () => {
      stop()

      return $.ui.close({ id: PANE })
    }
    const shown = areCardsShown ? [...urgent, ...cards] : urgent

    return (
      <Box flexDirection="column">
        {problem !== '' && <Text dimColor>{problem}</Text>}
        {problem === '' && <Text bold>{urgent.length === 0 ? 'Срочного нет' : `Ждут вас: ${urgent.length}`}</Text>}
        {age > STALE_S && <Text color="warning">Данные устарели: {Math.round(age / 60)} мин назад</Text>}
        <Button key="close" label="Закрыть" onPress={close} />
        {cards.length > 0 && (
          <Button
            key="cards"
            label={`Вопросы по задачам: ${cards.length} — ${areCardsShown ? 'скрыть' : 'показать'}`}
            onPress={() => update($, isExpanded, was => !was)}
          />
        )}
        {shown.length > 0 && (
          <Box flexDirection="column" overflowY="scroll" paddingRight={3}>
            {shown.map(one => (
              <Box flexDirection="column">
                <Text>
                  · {Object.hasOwn(MARK, one.kind) ? MARK[one.kind] : one.kind}: {one.text}
                </Text>
                {one.where !== '' && <Text dimColor>  {one.where}</Text>}
              </Box>
            ))}
          </Box>
        )}
      </Box>
    )
  })
}
