// The emulator and the USB floppy drive: a real disk read into an image and mounted as a working copy, and what the
// ST wrote to a working copy put back on a real disk. The reads and writes are the ordinary USB disk jobs
// (domain.ts); this file only decides what happens when one ends and what the eject asks for first.
//
// Gaps / not covered: whether Hatari has flushed the ST's writes into the working copy by the time `emu.py eject`
// answers is from emu.py's own notes and one Hatari run (/data/retro/build/emu/usb/report.md), not from this file's
// tests, which fake the workers; no real disk is read or written here.
import { atom, update } from 'claude-code'

import type { AtariView } from '../types'

import { render } from './describe'
import type { Ran } from './describe'
import type { DiskEnd } from './domain'
import { usbImage, usbWrite } from './domain'
import { EMU_ALREADY, emuHeld, emuStart, startArgs } from './emu'
import type { StartInput } from './emu'
import { imagesDir, note, slot, stamp } from './state'
import type { Dollar } from './state'
import { busyText, run } from './work'

/** Whether the word names the USB drive (any letter case) rather than a file: a file really called usb is `./usb`. */
export const isUsb = (image: string | undefined): boolean => (image ?? '').trim().toLowerCase() === 'usb'

// The engine's scan wants each state value named in the file that writes it: the same atom as state.ts.
const view = atom({ plugin: 'atari-1040st', key: 'view' } as const, 'studio' as AtariView, { shape: 'view-1' })

/** One rule for whether an emu.py call worked: its exit code, an error event, or an answer that says ok: false. The worker's words when it did not. */
function workerFailure(ran: Ran): string | undefined {
  return ran.code !== 0 || ran.events.some(e => e.ev === 'error' || e.ok === false) ? render(ran) : undefined
}

const usbFile = (): string => `${imagesDir()}/usb-${stamp()}.st`

/** The disk was read to the last sector: the only end that is worth putting in the emulator. */
const complete = (end: DiskEnd): boolean => end.result?.op === 'read' && end.result.verdict === 'complete'

/** Why a read gave no image to go on with, for the note. */
function incomplete(end: DiskEnd, file: string, what: string): string {
  const why = end.stopped ? 'was stopped'
    : end.error ? `failed: ${end.error}`
    : end.result ? `ended ${end.result.verdict}: ${end.result.okSectors} of ${end.result.totalSectors} sectors read`
    : `ended with no result (exit ${String(end.code)})`
  return `${what}: the read of the USB disk ${why}, so nothing was inserted. The image file is ${file}; put it in by hand with /atari emu insert ${file}`
}

/** `emu insert usb`: read the disk in the USB drive, then insert that image as a working copy. */
export async function emuInsertUsb($: Dollar, drive: string[]): Promise<string> {
  if (drive.length === 0) drive = ['--drive', 'a']
  if (!emuHeld()) return 'the emulator is not running: /atari emu start usb reads the disk and starts it with that disk in A:'
  const file = usbFile()
  const text = await usbImage($, file, async end => {
    if (!complete(end)) {
      await note($, incomplete(end, file, 'emu insert usb'), 'warn')
      return
    }
    const ran = await run($, 'emu.py', ['insert', file, ...drive, '--copy'], 60000)
    const bad = workerFailure(ran)
    if (bad) {
      await note($, `emu insert usb: the insert failed (${bad}); nothing is in the drive. The image file is ${file}; put it in by hand with /atari emu insert ${file}`, 'warn')
      return
    }
    await note($, `emu insert usb: ${render(ran)}`, 'ok')
    await update($, view, (): AtariView => 'emulator')
  })
  return /^usb image started/.test(text) ? `${text}\nThe disk goes into the drive once every sector is read.` : text
}

/** `emu start usb [options]`: read the disk, then start the emulator with that image in A: as a working copy. */
export async function emuStartUsb($: Dollar, i: StartInput): Promise<string> {
  if (emuHeld()) return EMU_ALREADY
  const file = usbFile()
  const start: StartInput = { ...i, image: file, copy: true }
  // a bad option is told now, not after minutes of reading
  const bad = startArgs(start, { cols: 80, rows: 30, style: 'quad' })
  if (typeof bad === 'string') return bad
  const text = await usbImage($, file, async end => {
    if (!complete(end)) {
      await note($, incomplete(end, file, 'emu start usb'), 'warn')
      return
    }
    const answer = await emuStart($, start)
    if (answer === EMU_ALREADY || !emuHeld()) {
      await note($, `emu start usb: the emulator did not start with the disk (${answer}). The image file is ${file}; start with it by hand: /atari emu start ${file} --copy`, 'warn')
      return
    }
    await note($, `emu start usb: ${answer}`, 'info')
  })
  return /^usb image started/.test(text) ? `${text}\nThe emulator starts with that disk in A: (a working copy) once every sector is read.` : text
}

/**
 * `emu eject --to-usb` (confirmed by the caller): eject the drive's working copy, then write that file to the disk in
 * the USB drive. A write-protected or empty drive is refused first, as is a busy job slot, so nothing is ejected
 * that would then not be written.
 */
export async function emuEjectToUsb($: Dollar, d: 'a' | 'b'): Promise<string> {
  const drive = d.toUpperCase()
  if (slot.running) return `${busyText()}; nothing was ejected`
  const status = await run($, 'emu.py', ['status'], 30000)
  const statusBad = workerFailure(status)
  if (statusBad) return `the status call failed (${statusBad}): nothing was ejected and nothing was written to the USB drive`
  const ev = status.events.find(e => e.ev === 'emu_status')
  if (!ev || ev.running !== true) return 'the emulator is not running, so there is no disk to write to the USB drive: nothing was ejected'
  const copy = ev[`${d}_copy`]
  const mounted = ev[`${d}_mounted`]
  if (copy !== true || typeof mounted !== 'string' || !mounted) {
    return `drive ${drive}: holds no writable working copy (${ev[d] ? 'the disk is write-protected, so the ST cannot have changed it' : 'it is empty'}): nothing was ejected and nothing was written to the USB drive`
  }
  const ejected = await run($, 'emu.py', ['eject', '--drive', d], 30000)
  const answer = render(ejected)
  if (workerFailure(ejected)) return `${answer}\nthe eject failed: no write was started and nothing was written to the USB drive`
  let written: string
  try {
    written = await usbWrite($, mounted, false)
  } catch (err) {
    written = String(err)
  }
  if (/^usb write started/.test(written)) return `${answer}\n${written}`
  return `${answer}\nthe disk was ejected, but nothing was written to the USB drive (${written}). The working copy is kept at ${mounted}`
}
