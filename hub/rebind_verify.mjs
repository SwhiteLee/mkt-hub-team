// No CLI arguments or logs containing request data.
import {readFileSync} from 'node:fs';
import {createPublicKey, verify} from 'node:crypto';
try {
  const [spki, payload, signature, version] = JSON.parse(readFileSync(0, 'utf8'));
  if (version !== 1 && version !== 2) throw new Error('invalid version');
  const key = createPublicKey({key: Buffer.from(spki, 'base64url'), format:'der', type:'spki'});
  const valid = key.asymmetricKeyType === 'ed25519' &&
    verify(null, Buffer.from('MKT-DEVICE-V' + version + '.' + payload, 'ascii'), key, Buffer.from(signature, 'base64url'));
  process.exitCode = valid ? 0 : 2;
} catch {
  process.exitCode = 2;
}
