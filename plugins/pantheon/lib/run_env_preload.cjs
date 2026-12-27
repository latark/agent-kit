'use strict'
// Предзагрузка node для `pantheon outside run --env` (metis-1287, lib/outside_run.py): NODE_OPTIONS=--require этот файл.
// Ключ приходит дескриптором PANTHEON_RUN_FD (JSON {ИМЯ: значение}, файл уже удалён с диска), а не окружением: envp
// процесса видит любой процесс того же пользователя (KERN_PROCARGS2). В process.env он появляется только внутри node.
// Потомку node ключ уходит тем же дескриптором; из окружения любого потомка вырезается, в аргументах — отказ.
// Сеть: соединение с узлом из записи уходит в его туннель на 127.0.0.1, прочие узлы — ошибка. Граница — профиль
// песочницы (открыты только порты туннелей); эта часть нужна, чтобы клиенту базы не знать про туннель.
const fs = require('fs')
const net = require('net')
const cp = require('child_process')
const path = require('path')

const FD_NAME = 'PANTHEON_RUN_FD'
const FD = Number(process.env[FD_NAME] || -1)

let keys = {}
if (FD > 2) {
  try {
    const buf = Buffer.alloc(65536)
    const n = fs.readSync(FD, buf, 0, buf.length, 0) // с позиции 0: дескриптор один на всех потомков
    keys = JSON.parse(buf.toString('utf8', 0, n))
  } catch {
    process.stderr.write('pantheon run --env: ключ не прочитан из дескриптора\n')
    process.exit(97)
  }
}
const names = new Set(Object.keys(keys))
const values = Object.values(keys)
for (const k of names) process.env[k] = keys[k]

const holds = (s) => values.some((v) => String(s).includes(v))

function isNode(file) {
  return file === process.execPath || path.basename(String(file || '')) === 'node'
}

// Окружение и дескрипторы потомка: ключа в envPairs нет, узлу node — ещё один дескриптор с ключом. asSlot — запись
// дескриптора для spawn (число) и spawnSync ({type, fd}).
function guardChild(o, asSlot) {
  if (!o) return
  if (holds(o.file) || (o.args || []).some(holds)) {
    throw new Error('pantheon run --env: значение ключа в аргументах процесса запрещено')
  }
  let env = o.envPairs || Object.entries(process.env).map(([k, v]) => `${k}=${v}`)
  env = env.filter((p) => {
    const k = String(p).split('=', 1)[0]
    return !names.has(k) && k !== FD_NAME && !holds(p)
  })
  if (names.size && isNode(o.file)) {
    const s = o.stdio
    const list = Array.isArray(s) ? s.slice() : [s || 'pipe', s || 'pipe', s || 'pipe']
    while (list.length < 3) list.push('pipe')
    env.push(`${FD_NAME}=${list.length}`)
    list.push(asSlot(FD))
    o.stdio = list
  }
  o.envPairs = env
}

if (names.size) {
  const spawn = cp.ChildProcess.prototype.spawn // spawn, exec, execFile, fork
  cp.ChildProcess.prototype.spawn = function (o) {
    guardChild(o, (fd) => fd)
    return spawn.call(this, o)
  }
  const sync = process.binding('spawn_sync') // spawnSync, execSync, execFileSync
  const spawnSync = sync.spawn
  sync.spawn = function (o) {
    guardChild(o, (fd) => ({ type: 'fd', fd }))
    return spawnSync.call(this, o)
  }
  if (process.execve) {
    process.execve = () => {
      throw new Error('pantheon run --env: process.execve закрыт')
    }
  }
}

const tunnels = JSON.parse(process.env.PANTHEON_RUN_TUNNELS || 'null')
if (tunnels) {
  const connect = net.Socket.prototype.connect
  const local = new Set(['localhost', '127.0.0.1', '::1', ''])
  net.Socket.prototype.connect = function (...args) {
    const packed = Array.isArray(args[0]) // net.connect передаёт уже разобранные аргументы
    const list = packed ? args[0] : args
    let o = list[0]
    if (o === null || typeof o !== 'object') {
      if (typeof o === 'string' && !/^\d+$/.test(o)) return connect.apply(this, args) // путь сокета
      o = { port: o, host: typeof list[1] === 'string' ? list[1] : undefined }
    }
    if (o.path) return connect.apply(this, args)
    const host = String(o.host || '').toLowerCase()
    const port = tunnels[`${host}:${Number(o.port)}`]
    if (port) {
      const to = { ...o, host: '127.0.0.1', port }
      if (packed) {
        args[0][0] = to
        return connect.apply(this, args)
      }
      const cb = args.find((a) => typeof a === 'function')
      return cb ? connect.call(this, to, cb) : connect.call(this, to)
    }
    if (local.has(host)) return connect.apply(this, args) // решает профиль: открыты только порты туннелей
    const e = new Error(`pantheon run --env: узел ${host}:${o.port} не из записи списка`)
    e.code = 'EPERM'
    process.nextTick(() => this.destroy(e))
    return this
  }
}
