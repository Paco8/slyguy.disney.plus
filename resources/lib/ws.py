import os
import uuid
import json
import hmac
import struct
import hashlib
import threading
from base64 import b64encode, b64decode

import websocket
import pyaes
import arrow

from .constants import HEADERS, EDGE_SOURCE


AUTHENTICATED = 'urn:dss:transport:edge:event:authenticated'


def _padded(data):
    """pyaes wants whole segments and a frame payload rarely is one; the extra block only changes the
    output past the real data, and the caller trims it off."""
    return data + b'\x00' * (-len(data) % 16)


class EdgeError(Exception):
    pass


class PairedEdge(object):
    """The paired (encrypted) connection the android tv app uses. Frames are HMAC-SHA256 + AES-CFB
    with the algorithmParameter from connection-pairing, sent as binary frames."""

    PROTOCOL = 'vnd.dss.edge.paired.enc+json+binary'

    def __init__(self, url, ws_data, session_id, timeout=None):
        self._url = url + '?id=' + ws_data['pairing']['id']
        self._timeout = timeout
        self._ws = None
        self._ws_data = ws_data
        self._session_id = session_id
        self._sequence_number = 0

    def connect(self, **kwargs):
        if self._timeout is not None:
            kwargs['timeout'] = self._timeout

        headers = {
            'Sec-WebSocket-Key': b64encode(os.urandom(16)).decode('utf-8'),
            'Sec-WebSocket-Protocol': self.PROTOCOL,
        }
        self._ws = websocket.create_connection(self._url, suppress_origin=True,
                                               header=dict(HEADERS, **headers), **kwargs)

        rcv_data = self.recv_json()
        assert rcv_data['data']['verification'] == self._ws_data['pairing']['verification']

        self.send_json({
            'data': {'challengeCode': rcv_data['data']['challengeCode']},
            'id': str(uuid.uuid4()),
            'type': 'urn:dss:event:edge:sdk:pairingClientChallenge',
            'schemaurl': 'https://github.bamtech.co/schema-registry/schema-registry/blob/master/dss/event/edge/1.0.0/sdk/pairing-client-challenge.oas2.yaml',
            'source': EDGE_SOURCE,
            'time': arrow.utcnow().format('YYYY-MM-DDTHH:mm:ss.SSSZZ'),
            'datacontenttype': 'application/json; charset=utf-8',
            'subject': 'sessionId={}'.format(self._session_id),
        })

        rcv_data = self.recv_json()
        if not rcv_data or rcv_data.get('type') != AUTHENTICATED:
            raise EdgeError('Authentication failed: {}'.format(str(rcv_data)[:200]))

    def send(self, frame, opcode=None):
        if opcode is None:
            self._ws.send(frame)
        else:
            self._ws.send(frame, opcode=opcode)

    def recv(self):
        try:
            return self._ws.recv()
        except Exception:
            return None

    def close(self):
        try:
            if self._ws:
                self._ws.close()
        except Exception:
            pass

        self._ws = None

    def send_json(self, payload):
        self.send(self._encrypt_websocket_frame(payload), opcode=0x2)

    def recv_json(self):
        frame = self.recv()
        if not frame:
            return None

        return self._decrypt_websocket_frame(frame)

    def _decrypt_websocket_frame(self, frame):
        assert frame, "No data returned"

        algo_param = b64decode(self._ws_data['algorithmParameter'])
        aes_key = bytes(algo_param[:16])
        hmac_key = bytes(algo_param[16:48])

        hmac_received = frame[:32]
        ciphertext = frame[32:]

        h = hmac.new(hmac_key, ciphertext, hashlib.sha256)
        assert hmac.compare_digest(h.digest(), hmac_received), "HMAC mismatch"

        iv = frame[40:56]
        ciphertext = frame[56:]

        plaintext = self._cfb(aes_key, iv).decrypt(_padded(ciphertext))[:len(ciphertext)]
        return json.loads(plaintext.decode('utf-8'))

    def _encrypt_websocket_frame(self, data):
        self._sequence_number += 1

        algo_param = b64decode(self._ws_data['algorithmParameter'])
        aes_key = bytes(algo_param[:16])
        hmac_key = bytes(algo_param[16:48])

        plaintext = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode('utf-8')

        iv = os.urandom(16)
        seq_num_bytes = struct.pack('>Q', self._sequence_number)

        ciphertext = self._cfb(aes_key, iv).encrypt(_padded(plaintext))[:len(plaintext)]
        buffer = seq_num_bytes + iv + ciphertext
        h = hmac.new(hmac_key, buffer, hashlib.sha256)
        hmac_value = h.digest()
        return hmac_value + buffer

    @staticmethod
    def _cfb(aes_key, iv):
        return pyaes.AESModeOfOperationCFB(aes_key, iv=iv, segment_size=16)


class DeviceLogin(PairedEdge):
    def __init__(self, url, ws_data, session_id):
        super(DeviceLogin, self).__init__(url, ws_data, session_id)
        self._token_data = None
        self._stop = False
        self._thread = None

    def connect(self):
        super(DeviceLogin, self).connect()

        self._thread = threading.Thread(target=self._worker)
        self._thread.daemon = True
        self._thread.start()

    def token_data(self):
        return self._token_data

    @property
    def result(self):
        return self._token_data is not None

    def is_alive(self):
        return bool(self._thread) and self._thread.is_alive()

    def stop(self):
        self._stop = True
        self.close()
        if self._thread:
            self._thread.join()

    def _worker(self):
        while not self._stop:
            data = self.recv_json()
            if not data:
                break

            if 'urn:dss:event:offDeviceLogin:refresh'.lower() in data['type'].lower():
                self._token_data = data['data']
                break
