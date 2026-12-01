import {sha256} from '@noble/hashes/sha2.js'

self.onmessage = async (event: MessageEvent<ArrayBuffer | File>) => {
  const hash = sha256.create()
  const data = event.data
  if (data instanceof Blob) {
    const step = 1024 * 1024
    for (let offset = 0; offset < data.size; offset += step) {
      hash.update(new Uint8Array(await data.slice(offset, offset + step).arrayBuffer()))
    }
  } else {
    hash.update(new Uint8Array(data))
  }
  self.postMessage(Array.from(hash.digest(), byte => byte.toString(16).padStart(2,'0')).join(''))
}
