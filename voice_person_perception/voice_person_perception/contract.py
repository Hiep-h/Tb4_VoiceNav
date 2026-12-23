"""Wire format shared with the executor; the written spec is INTERFACE.md."""

import json

SCHEMA_VERSION = 1

SPEECH_TEXT_TOPIC = '/speech_text'
VOICE_INTENT_TOPIC = '/voice/intent'  # docs/interfaces.md section 2 (team contract)
PERSON_TOPIC = '/person_detections'
ASR_MUTE_TOPIC = '/asr_mute'
ASR_STATUS_TOPIC = '/asr_status'
GESTURE_TOPIC = '/hri/gesture'  # gesture_node -> mission_manager: 👍 / ✋ held at the camera
# mission_manager -> camera nodes: what the robot camera is for now (latched String)
CAMERA_MODE_TOPIC = '/hri/camera_mode'
MODE_PERSON = 'person'    # driving / idle: person detection at full rate, gestures off
MODE_GESTURE = 'gesture'  # waiting at a station: gestures on, person detection slowed
MODE_QR = 'qr'            # at the drop-off, recipient's code not shown yet: QR + gestures on
QR_TOPIC = '/hri/qr'      # qr_node -> mission_manager: text of a QR code at the camera
# mission_manager -> asr_node (latched Bool): False while the robot drives, True when it stands
ASR_GATE_TOPIC = '/asr_gate'
ASR_LISTEN_TOPIC = '/asr_listen'  # push-to-talk: True = listen for one sentence, False = cancel

# asr_node states shown by voice_gui
ASR_MUTED = 'muted'              # muted by the executor (/asr_mute), e.g. while robot speaks
ASR_IDLE = 'idle'                # push-to-talk: waiting for the button
ASR_CALIBRATING = 'calibrating'  # measuring room noise, keep quiet
ASR_LISTENING = 'listening'      # waiting for speech
ASR_SPEECH = 'speech'            # someone is talking
ASR_RECOGNIZING = 'recognizing'  # utterance sent to the recogniser

# Team contract (docs/interfaces.md 0.1), plus UNKNOWN for sentences that are
# not a command (published only when publish_unknown is on).
INTENT_CREATE_DELIVERY = 'CREATE_DELIVERY'
INTENT_GET_STATUS = 'GET_STATUS'
INTENT_PAUSE = 'PAUSE'
INTENT_RESUME = 'RESUME'
INTENT_CHANGE_DESTINATION = 'CHANGE_DESTINATION'
INTENT_CANCEL = 'CANCEL'
INTENT_UNKNOWN = 'UNKNOWN'
# extra, outside interfaces.md 0.1 (like mission_manager's GO_DOCK/UNDOCK): "về sạc"
INTENT_GO_DOCK = 'GO_DOCK'
INTENT_GET_BATTERY = 'GET_BATTERY'   # extra: "pin còn bao nhiêu"
# extra, for ordering by voice only (mission_manager voice_policy 'voice'):
INTENT_CONFIRM_LOADED = 'CONFIRM_LOADED'      # "đã bỏ hàng lên"
INTENT_CONFIRM_UNLOADED = 'CONFIRM_UNLOADED'  # "đã nhận hàng"
INTENT_YES = 'YES'   # "đúng rồi": answer to the robot's question, or "done" at a station
INTENT_NO = 'NO'     # "không", "sai rồi": answer to the robot's question
INTENT_VERIFY_PIN = 'VERIFY_PIN'   # "mã PIN 4 8 2 9": the order's code at the drop-off
STATION_INTENTS = (INTENT_CREATE_DELIVERY, INTENT_CHANGE_DESTINATION)
INPUT_CHANNEL_VOICE = 'VOICE'


def dumps(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(',', ':'))


def make_speech_text(stamp, text, asr_conf, latency_s, engine=None, audio_s=None):
    out = {
        'v': SCHEMA_VERSION,
        'stamp': round(stamp, 3),
        'text': text,
        'asr_conf': round(asr_conf, 3),
        'latency_s': round(latency_s, 3),
    }
    if engine:
        out['engine'] = engine        # which recogniser produced the text
    if audio_s is not None:
        out['audio_s'] = round(audio_s, 2)  # length of the sentence sent to it
    return out


def make_voice_intent(request_id, stamp, text, intent, source_station, destination_station,
                      confidence, needs_confirm, candidates, recipient=None, pin=None):
    """Message on /voice/intent. The first six keys are the team contract
    (docs/interfaces.md section 2); the rest are extra information."""
    return {
        'request_id': request_id,
        'intent': intent,
        'source_station': source_station,
        'destination_station': destination_station,
        'confidence': round(float(confidence), 3),
        'input_channel': INPUT_CHANNEL_VOICE,
        # extra (not in the contract): what was heard and whether to ask back
        'text': text,
        'needs_confirm': bool(needs_confirm),
        'candidates': candidates,
        'stamp': round(stamp, 3),
        # extra: who the goods are for ("giao tới B cho anh Hùng"), shown on the order
        'recipient': recipient,
        # extra: the order's 4-digit code read out at the drop-off (intent VERIFY_PIN)
        'pin': pin,
    }


def make_gesture(stamp, gesture, score):
    return {'v': SCHEMA_VERSION, 'stamp': round(stamp, 3), 'gesture': gesture,
            'score': round(float(score), 2)}


def make_person(track_id, distance_m, bearing_deg, confidence, approaching, source=None):
    out = {
        'id': None if track_id is None else int(track_id),
        'distance_m': None if distance_m is None else round(float(distance_m), 2),
        'bearing_deg': round(float(bearing_deg), 1) + 0.0,
        'confidence': round(float(confidence), 2),
        'approaching': bool(approaching),
    }
    if source:
        out['source'] = source  # depth | height | width (rough, no depth camera)
    return out


def make_person_message(stamp, persons, healthy, frame_age_s):
    return {
        'v': SCHEMA_VERSION,
        'stamp': round(stamp, 3),
        'healthy': healthy,
        'frame_age_s': None if frame_age_s is None else round(frame_age_s, 2),
        'persons': persons,
    }


def make_asr_status(stamp, state, level, threshold, backend, fallback, backup_ready,
                    push_to_talk, backup_failed=False, mic_off=False, mic_driving=False):
    return {
        'v': SCHEMA_VERSION,
        'stamp': round(stamp, 3),
        'state': state,
        'level': round(float(level), 1),
        'threshold': round(float(threshold), 1),
        'backend': backend,
        'fallback': fallback,
        'backup_ready': backup_ready,
        # the backup failed to load (backup_ready false for good, not "still loading")
        'backup_failed': bool(backup_failed),
        'push_to_talk': push_to_talk,
        # muted by the operator, not only while the robot speaks
        'mic_off': bool(mic_off),
        # closed because the robot is driving (mic_at_station)
        'mic_driving': bool(mic_driving),
    }


def make_qr(stamp, text):
    return {'v': SCHEMA_VERSION, 'stamp': round(stamp, 3), 'text': str(text)}
