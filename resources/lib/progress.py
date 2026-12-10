import datetime
import uuid
from time import time

from .constants import APP_VERSION, CLIENT_ID, EDGE_SOURCE, RESUME_MIN_POSITION, SDK_VERSION


INTERVAL = 30

STARTUP = 'urn:dss:event:client:playback:startup:v1'
ACTIVITY = 'urn:dss:event:client:playback:event:v1'
HEARTBEAT = 'urn:dss:event:client:playback:heartbeat:v1'

_SCHEMA = ('https://github.bamtech.co/schema-registry/schema-registry-qoe/blob/'
           'fd1198aa55296ff75a10caae08fc34398cd42dea/smithy/dss/event/qoe/client/playback/v1/')
SCHEMAS = {
    STARTUP: _SCHEMA + 'playback-startup.smithy',
    ACTIVITY: _SCHEMA + 'playback.smithy',
    HEARTBEAT: _SCHEMA + 'playback-heartbeat.smithy',
}

# envelope field, context key. The app also reports a pile of QoE/analytics fields, only the
# fields that identify the playback are needed to store the playhead.
_OPTIONAL = (
    ('entityId', 'entity_id'),
    ('actionInfoBlock', 'action_info'),
    ('playbackInfoBlock', 'playback_info'),
    ('subscriptionId', 'subscription_id'),
    ('fguid', 'fguid'),
)

STARTUP_ACTIVITIES = ('requested', 'fetched', 'preparing', 'masterFetched', 'drmKeyFetched',
                      'variantFetched', 'variantFetched', 'initialized', 'ready')

# The event edge's http fallback (eventEdge.connectionManagerExtras.httpFallbackEnabled) batches the same
# envelopes behind a client block that describes the sdk, the app and the device.
CLIENT = {
    'sdk': {
        'version': SDK_VERSION,
        'platform': 'android',
        'clientId': CLIENT_ID,
        'deviceFamily': 'android',
    },
    'application': {
        'id': 'com.disney.disneyplus',
        'version': APP_VERSION,
    },
    'device': {
        'manufacturer': 'NVIDIA',
        'model': 'SHIELD Android TV',
        'operatingSystem': 'Android v11',
        'operatingSystemVersion': '11',
    },
}

# Static values from the android tv capture. The server does not store a playhead without them:
# identity-only fields, mediaFetchSucceeded alone, the cdn/playlist/video half and the ads/max/media half
# were each acked but never stored, while the full set stores immediately (verified against a real
# playback). The *values* do not matter (nonsense placeholders stored too), only the presence of the
# fields - so keep the set together and keep the values neutral/app-shaped.
_STATIC = {
    'adInsertionType': 'sgai',
    'adSessionId': '00000000-0000-0000-0000-000000000000',
    'audioBitrate': 0,
    'bufferSegmentDuration': 0,
    'cdnName': 'cdn',
    'clientGroupIds': '-1',
    'containsSmashed': False,
    'hasAds': False,
    'hasDisclaimers': False,
    'hasNetworkBumpers': False,
    'hasPromos': False,
    'hasSlugs': False,
    'hasTuneInCards': False,
    'maxAllowedVideoBitrate': 0,
    'maxAttainedBitrate': 0,
    'maxConcurrents': 4.0,
    'maxContentAudioType': 'ATMOS',
    'maxContentResolution': '3840x2160',
    'maxDeviceAudioType': 'none',
    'maxDeviceResolution': 'none',
    'maxTierAudioType': 'ATMOS',
    'maxTierResolution': 'UHD',
    'mediaBytesDownloaded': 0,
    'mediaDownloadTotalCount': 0,
    'mediaDownloadTotalTime': 0,
    'mediaFetchSucceeded': True,
    'playlistAudioChannels': 2,
    'playlistAudioCodec': 'mp4a.40.2',
    'playlistAudioLanguage': 'en',
    'playlistAudioName': 'audio',
    'playlistAudioTrackType': 'unknown',
    'videoAverageBitrate': 0,
    'videoBitrate': 0,
    'videoPlayerName': 'MediaX/NVE',
    'videoPlayerVersion': '4.12.2',
}


def context(session_id, session, profile_id, media_id=None, subscription_id=None, entity_id=None,
            action_info=None, playback_info=None, title=None, stream_url=None, duration_ms=0,
            started_at=None, fguid=None, pbo_version=None, **kwargs):
    entitlements = session.get('entitlements') or []

    return {
        'session_id': session_id,
        'server_session_id': session.get('sessionId'),
        'profile_id': profile_id,
        'media_id': media_id,
        'subscription_id': subscription_id,
        'subscription_type': 'NO_ADS_REQUIRED' if 'DISNEY_PLUS_NO_ADS' in entitlements else 'ADS_REQUIRED',
        'experiments': [_experiment(row) for row in session.get('experiments') or [] if row.get('featureId')],
        'entity_id': entity_id,
        'action_info': action_info,
        'playback_info': playback_info,
        'fguid': fguid,
        'pbo_version': pbo_version,
        'title': title or 'n/a - video-art - mediaId:{}'.format(media_id or ''),
        'stream_url': stream_url or '',
        'duration_ms': int(duration_ms or 0),
        'started_at': int(started_at or time() * 1000),
        'activity_session_id': str(uuid.uuid4()),
        'page_view_id': str(uuid.uuid4()),
        'interaction_id': str(uuid.uuid4()),
        'cp_session_id': str(uuid.uuid4()),
    }


def _experiment(row):
    return {
        'experimentPlatform': 'weapon_x',
        'experimentFeatureId': row['featureId'],
        'experimentId': row['featureId'],
        'variantId': row.get('variantId'),
    }


def build_events(ctx, playhead, interval=INTERVAL, first=False, now=None):
    """The envelopes reported for one callback. The first one also opens the playback session"""
    now = int(now or time() * 1000)
    playhead = int(playhead)

    events = []
    if first:
        for activity in STARTUP_ACTIVITIES:
            data = _data(ctx, now, {
                'startupActivity': activity,
                'requestedStartTime': now,
                'playbackIntent': 'userAction',
            })
            events.append(_event(STARTUP, data, ctx, now))

        events.append(_event(ACTIVITY, _data(ctx, now, {
            'playbackActivity': 'started',
            'playheadPosition': playhead,
            'cause': 'user',
            'periodType': 'deprecated',
            'presentationType': 'unknown',
            'playbackIntent': 'userAction',
        }), ctx, now))

    events.append(_event(HEARTBEAT, _data(ctx, now, {
        'playheadPosition': playhead,
        'playbackDuration': int(interval) * 1000,
        'playbackState': 'playing',
        'sampleType': 'periodic',
        'subtitleVisibility': False,
        'periodType': 'deprecated',
        'presentationType': 'unknown',
        'totalVst': max(0, now - ctx['started_at']),
        'videoStartTimestamp': ctx['started_at'],
    }), ctx, now))

    return events


def _data(ctx, now, extra):
    data = dict(_STATIC)
    data.update({
        'partner': 'disney',
        'productType': 'VOD',
        'streamType': 'VOD',
        'pboVersion': int(ctx.get('pbo_version') or 7),
        'playbackSessionId': ctx['session_id'],
        'activitySessionId': ctx['activity_session_id'],
        'pageViewId': ctx['page_view_id'],
        'interactionId': ctx['interaction_id'],
        'cpSessionId': ctx['cp_session_id'],
        'cpVideoIndex': 0,
        'mediaTitle': ctx['title'],
        'streamUrl': ctx['stream_url'],
        'contentKeys': {},
        'contentDurationMs': ctx['duration_ms'],
        'experimentKeys': [],
        'experiments': ctx['experiments'],
        'localMedia': False,
        'preloaded': False,
        'networkType': 'unknown',
        'serverGroupIds': '-1',
        'subscriptionType': ctx['subscription_type'],
        'monotonicTimestamp': max(0, now - ctx['started_at']),
    })

    for key, context_key in _OPTIONAL:
        if ctx.get(context_key):
            data[key] = ctx[context_key]

    data.update(extra)
    return data


def envelope(events):
    return {'client': CLIENT, 'events': events}


def position_from_state(user_state, duration=0):
    """Seconds into the title, from the row's duration and disney's own numbers.

    `secondsRemaining` gives the position exactly, `progressPercentage` only approximately - it is rounded
    and reads 100 while a second or two is still left.
    """
    progress = user_state.get('progress') or {}
    percentage = progress.get('progressPercentage') or 0
    remaining = progress.get('secondsRemaining')

    if not duration:
        return None
    if remaining is not None:
        return int(duration - remaining)
    return int(percentage / 100.0 * duration)


def list_state(user_state, duration=0):
    """(finished, has_progress) for a listed row, so the tick and the in-progress marker agree with the
    position the play route will actually resume from."""
    progress_state = user_state.get('progress') or {}
    percentage = progress_state.get('progressPercentage') or 0
    remaining = progress_state.get('secondsRemaining')

    # only nothing-left means finished: a title with a second or two to go still gets a resume point (and
    # the play route prompts for it), because the percentage is rounded up to 100 well before the end
    finished = percentage >= 100 if remaining is None else remaining <= 0
    if finished:
        return True, False

    position = position_from_state(user_state, duration)
    # the gate only applies when the position could actually be derived; otherwise trust any progress
    has_progress = percentage > 0 if position is None else position >= RESUME_MIN_POSITION
    return False, has_progress


def _event(etype, data, ctx, now):
    return {
        'data': data,
        'datacontenttype': 'application/json; charset=utf-8',
        'subject': 'sessionId={},profileId={}'.format(ctx.get('server_session_id') or '', ctx.get('profile_id') or ''),
        'source': EDGE_SOURCE,
        'type': etype,
        'schemaurl': SCHEMAS[etype],
        'id': str(uuid.uuid4()),
        'time': _iso_time(now),
    }


def _iso_time(ms):
    ms = int(ms)
    try:
        stamp = datetime.datetime.fromtimestamp(ms / 1000.0, datetime.timezone.utc)
    except AttributeError:
        stamp = datetime.datetime.utcfromtimestamp(ms / 1000.0)

    return stamp.strftime('%Y-%m-%dT%H:%M:%S.') + '{:03d}Z'.format(ms % 1000)
