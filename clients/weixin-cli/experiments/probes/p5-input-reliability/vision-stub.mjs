// Loopback stand-in for the vision endpoint used by the Weixin drivers (development experiments only).
// Answers POST <any path> with a fixed JSON per driver step. Never stores images: only the step name,
// request size and PNG dimensions are appended to the log.
//   node vision-stub.mjs --port 18765 --log <file> [--max-seconds 600] [--composer-inset 0]
import http from 'node:http'
import fs from 'node:fs'

const args = process.argv.slice(2)
const opt = (name, fallback) => {
  const i = args.indexOf('--' + name)
  return i >= 0 && i + 1 < args.length ? args[i + 1] : fallback
}
const port = Number(opt('port', '18765'))
const log = opt('log', null)
const maxSeconds = Number(opt('max-seconds', '600'))
const inset = Number(opt('composer-inset', '0'))

function pngSize(dataUrl) {
  const marker = 'base64,'
  const at = dataUrl.indexOf(marker)
  if (at < 0) return ''
  const head = Buffer.from(dataUrl.slice(at + marker.length, at + marker.length + 44), 'base64')
  if (head.length < 24 || head[1] !== 0x50 || head[2] !== 0x4e || head[3] !== 0x47) return ''
  return { width: head.readUInt32BE(16), height: head.readUInt32BE(20) }
}

const started = Date.now()
let requests = 0
const server = http.createServer((req, res) => {
  const chunks = []
  req.on('data', (c) => chunks.push(c))
  req.on('end', () => {
    const body = Buffer.concat(chunks).toString('utf8')
    let step = 'other'
    if (body.includes('UI layout inspector')) step = 'layout'
    else if (body.includes('result-list extractor')) step = 'list'
    else if (body.includes('Locate an editable control')) step = 'composer'
    let answer = '{}'
    let png = ''
    const size = pngSize(body)
    if (size) {
      png = ` png=${size.width}x${size.height}`
      if (step === 'composer') {
        const x = inset > 0 ? inset : Math.floor(size.width / 2)
        const y = inset > 0 ? inset : Math.floor(size.height / 2)
        answer = JSON.stringify({ x, y })
      }
    } else if (step === 'composer') answer = JSON.stringify({ x: 20, y: 20 })
    if (step === 'layout') answer = JSON.stringify({ two_column: true })
    if (step === 'list') answer = JSON.stringify({ items: [] })
    requests++
    if (log) fs.appendFileSync(log, `${new Date().toISOString()} step=${step} body=${body.length}${png}\n`)
    const payload = Buffer.from(JSON.stringify({ content: answer }))
    res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Content-Length': payload.length })
    res.end(payload)
  })
})
server.listen(port, '127.0.0.1', () => {
  if (log) fs.appendFileSync(log, `${new Date().toISOString()} listening port=${port}\n`)
})
setTimeout(() => {
  if (log) fs.appendFileSync(log, `${new Date().toISOString()} stopped requests=${requests}\n`)
  server.close(() => process.exit(0))
}, maxSeconds * 1000).unref()
