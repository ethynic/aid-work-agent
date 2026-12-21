/** Private pipe only. This process never reads files or accepts commands to execute. */
import koffi from 'koffi'

const crypt = koffi.load('crypt32.dll')
koffi.struct('WecomDataBlob', { length: 'uint32', data: 'void *' })
const protect = crypt.func('int __stdcall CryptProtectData(WecomDataBlob *, void *, void *, void *, void *, uint32, _Out_ WecomDataBlob *)')
const unprotect = crypt.func('int __stdcall CryptUnprotectData(WecomDataBlob *, void *, void *, void *, void *, uint32, _Out_ WecomDataBlob *)')
const kernel = koffi.load('kernel32.dll')
const free = kernel.func('void * __stdcall LocalFree(void *)')
const size = kernel.func('size_t __stdcall LocalSize(void *)')
const CRYPTPROTECT_UI_FORBIDDEN = 1

function transform(input: Buffer, encrypt: boolean): Buffer {
  const out = { length: 0, data: null }
  try {
    if (!(encrypt ? protect : unprotect)({ length: input.length, data: input },
      null, null, null, null, CRYPTPROTECT_UI_FORBIDDEN, out)) throw new Error('DPAPI failed')
    if (!out.data || out.length > size(out.data)) throw new Error('DPAPI output unavailable')
    const bytes = Buffer.from(koffi.view(out.data, out.length))
    try { return Buffer.from(bytes) } finally { bytes.fill(0) }
  } finally {
    input.fill(0)
    if (out.data) free(out.data)
  }
}

process.on('message', ({ id, encrypt, input }) => {
  if (typeof encrypt !== 'boolean' || !Buffer.isBuffer(input)) process.exit(1)
  const data = transform(input, encrypt)
  process.send!({ id, data }, () => data.fill(0))
})
