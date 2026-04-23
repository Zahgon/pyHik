"""
pyhik.hikvision
~~~~~~~~~~~~~~~~~~~~
Provides api for Hikvision events
Copyright (c) 2016-2021 John Mihalic <https://github.com/mezz64>
Licensed under the MIT license.

Based on the following api documentation:
System:
http://oversea-download.hikvision.com/uploadfile/Leaflet/ISAPI/HIKVISION%20ISAPI_2.0-IPMD%20Service.pdf
Imaging:
http://oversea-download.hikvision.com/uploadfile/Leaflet/ISAPI/HIKVISION%20ISAPI_2.0-Image%20Service.pdf
"""
import time
import datetime
from dataclasses import dataclass
import logging
import uuid
from urllib.parse import quote

try:
    import xml.etree.cElementTree as ET
except ImportError:
    import xml.etree.ElementTree as ET

import threading
import requests
from requests.auth import HTTPDigestAuth

# Make pydispatcher optional to support legacy implentations
# New usage should implement the event_callback
try:
    from pydispatch import dispatcher
except ImportError:
    dispatcher = None

from pyhik.watchdog import Watchdog
from pyhik.constants import (
    DEFAULT_PORT, DEFAULT_RTSP_PORT, DEFAULT_HEADERS, XML_NAMESPACE, SENSOR_MAP,
    CAM_DEVICE, NVR_DEVICE, CONNECT_TIMEOUT, READ_TIMEOUT, SNAPSHOT_TIMEOUT,
    RECORDING_SEARCH_TIMEOUT, CONTEXT_INFO, CONTEXT_TRIG, CONTEXT_MOTION,
    CONTEXT_ALERT, CHANNEL_NAMES, ID_TYPES, VALID_NOTIFICATION_METHODS,
    __version__)

# Register the default namespace to avoid ns0: prefixes in serialized XML
ET.register_namespace('', XML_NAMESPACE)


_LOGGING = logging.getLogger(__name__)


@dataclass
class Recording:
    """Represents a recording from the Hikvision device."""

    source_id: str
    track_id: int
    start_time: datetime.datetime
    end_time: datetime.datetime
    content_type: str
    playback_uri: str


@dataclass
class RecordingDay:
    """Represents a day with recordings available."""

    date: datetime.datetime
    has_recordings: bool


@dataclass
class VideoChannel:
    """Represents a video input channel on a Hikvision device."""

    id: int
    name: str
    enabled: bool = True

# Hide nuisance requests logging
logging.getLogger('urllib3').setLevel(logging.ERROR)


"""
Things still to do:
 - Support status of day/night and switching

IR switch URL:
http://X.X.X.X/ISAPI/Image/channels/1/ircutFilter
report IR status and allow

"""

# pylint: disable=too-many-instance-attributes
class HikCamera(object):
    """Creates a new Hikvision api device."""

    def __init__(self, host=None, port=DEFAULT_PORT,
                 usr=None, pwd=None, verify_ssl=True):
        """Initialize device."""

        _LOGGING.debug("pyHik %s initializing new hikvision device at: %s",
                       __version__, host)

        self.event_states = {}

        self.watchdog = Watchdog(300.0, self.watchdog_handler)

        if not host:
            _LOGGING.error('Host not specified! Cannot continue.')
            return

        self.host = host
        self.usr = usr
        self.pwd = pwd
        self.cam_id = 0
        self.name = ''
        self.device_type = None
        self.motion_detection = None
        self._motion_detection_xml = None

        self.root_url = '{}:{}'.format(host, port)

        self.namespace = {
            CONTEXT_INFO: None,
            CONTEXT_TRIG: None,
            CONTEXT_ALERT: None,
            CONTEXT_MOTION: None
        }

        # Build requests session for main thread API calls (snapshots, etc.)
        # Default to basic authentication. It will change to digest inside
        # get_device_info if basic fails
        self.hik_request = requests.Session()
        self.hik_request.verify = verify_ssl
        self.hik_request.auth = (usr, pwd)
        self.hik_request.headers.update(DEFAULT_HEADERS)

        # Separate session for the alert stream daemon thread.
        # requests.Session is NOT thread-safe, so the stream thread
        # must not share a session with main-thread API calls.
        self.hik_request_stream = requests.Session()
        self.hik_request_stream.verify = verify_ssl
        self.hik_request_stream.auth = (usr, pwd)
        self.hik_request_stream.headers.update(DEFAULT_HEADERS)

        # Define event stream processing thread
        self.kill_thrd = threading.Event()
        self.reset_thrd = threading.Event()
        self.thrd = threading.Thread(
            target=self.alert_stream, args=(self.reset_thrd, self.kill_thrd,))
        self.thrd.daemon = False

        # Callbacks
        self._updateCallbacks = []

        self.initialize()

    @property
    def get_id(self):
        """Returns unique camera/nvr identifier."""
        pass

    @property
    def get_name(self):
        """Return camera/nvr name."""
        pass

    @property
    def get_type(self):
        """Return device type."""
        pass

    @property
    def current_event_states(self):
        """Return Event states dictionary"""
        pass

    @property
    def current_motion_detection_state(self):
        """Return current state of motion detection property"""
        pass

    def get_motion_detection(self):
        """Fetch current motion state from camera"""
        pass

    def enable_motion_detection(self):
        """Enable motion detection"""
        pass

    def disable_motion_detection(self):
        """Disable motion detection"""
        pass

    def _set_motion_detection(self, enable):
        """Set desired motion detection state on camera"""
        pass

    def get_snapshot(self, channel=1):
        """
        Fetch a snapshot image from the camera.

        Args:
            channel: The channel number (1-based). For NVR devices, this is
                     the camera channel. For standalone cameras, use 1.

        Returns:
            bytes: The snapshot image data, or None if the request fails.
        """
        pass

    def get_stream_url(self, channel=1, protocol='rtsp', stream_type=1):
        """
        Get the streaming URL for a camera channel.

        Args:
            channel: The channel number (1-based). For NVR devices, this is
                     the camera channel. For standalone cameras, use 1.
            protocol: The streaming protocol ('rtsp' is currently supported).
            stream_type: Stream type (1 for main stream, 2 for sub stream).

        Returns:
            str: The stream URL with encoded credentials, or None if protocol
                 is not supported.
        """
        pass

    def get_channels(self):
        """
        Get the list of available channels.

        For NVR devices, returns a list of channel numbers based on the
        event triggers. For standalone cameras, returns [1].

        Returns:
            list: List of available channel numbers (1-based).
        """
        pass

    def add_update_callback(self, callback, sensor):
        """Register as callback for when a matching device sensor changes."""
        pass

    def _do_update_callback(self, msg):
        """Call registered callback functions."""
        pass

    def element_query(self, element, context):
        """Build tree query for a given element and context."""
        pass

    def fetch_namespace(self, tree, context):
        """Determine proper namespace to find given element."""
        pass

    def initialize(self):
        """Initialize deviceInfo and available events."""
        pass

    def get_device_info(self):
        """Parse deviceInfo into dictionary."""
        pass

    def get_event_triggers(self, notification_methods=None):
        """
        Returns dict of supported events.
        Key = Event Type
        List = Channels that have that event activated

        Args:
            notification_methods: Set of notification method strings to accept.
                Defaults to {'center', 'HTTP'}. For NVRs, you may want to include
                additional methods like 'record', 'email', 'beep'.
        """
        pass

    def watchdog_handler(self):
        """Take care of threads if wachdog expires."""
        pass

    def disconnect(self):
        """Disconnect from event stream."""
        pass

    def start_stream(self):
        """Start thread to process event stream."""
        pass

    def alert_stream(self, reset_event, kill_event):
        """Open event stream."""
        pass

    def process_stream(self, tree):
        """Process incoming event stream packets."""
        pass

    def update_stale(self):
        """Update stale active statuses"""
        pass

    def publish_changes(self, etype, echid):
        """Post updates for specified event type."""
        pass

    def fetch_attributes(self, event, channel):
        """Returns attribute list for a given event/channel."""
        pass

    def update_attributes(self, event, channel, attr):
        """Update attribute list for current event/channel."""
        pass

    def inject_events(self, events):
        """Inject discovered events into the camera's event_states.

        This allows the camera to track events that wouldn't normally be
        detected, such as those from NVRs with non-standard notification
        methods.

        Args:
            events: Dict mapping event type names to lists of channel numbers.
        """
        for event_name, channels in events.items():
            for channel in channels:
                # Only add if not already present
                if event_name not in self.event_states:
                    self.event_states[event_name] = []

                # Check if this channel is already tracked
                channel_exists = any(
                    sensor[1] == channel for sensor in self.event_states[event_name]
                )
                if not channel_exists:
                    # Add the event state: [is_active, channel, count, last_update_time]
                    self.event_states[event_name].append(
                        [False, channel, 0, datetime.datetime.now()]
                    )

    def get_recording_days(self, track_id, start_date, end_date):
        """Get days with recordings available.

        Args:
            track_id: The track ID to search (e.g., 101 for channel 1).
            start_date: Start of the search range (datetime).
            end_date: End of the search range (datetime).

        Returns:
            List of RecordingDay objects sorted by date descending.
        """
        pass

    def search_recordings(self, track_id, start_time, end_time, max_results=100):
        """Search for recordings in a time range.

        Args:
            track_id: The track ID to search (e.g., 101 for channel 1).
            start_time: Start of the search range (datetime).
            end_time: End of the search range (datetime).
            max_results: Maximum number of results to return.

        Returns:
            List of Recording objects sorted by start_time descending.
        """
        pass

    def _parse_recording_results(self, root):
        """Parse search results from XML response.

        Args:
            root: The root element of the XML response.

        Returns:
            List of Recording objects.
        """
        pass


def inject_events_into_camera(camera, events):
    """Inject discovered events into the pyhik camera's event_states.

    This allows the camera to track events that wouldn't normally be detected.

    Args:
        camera: A HikCamera instance.
        events: Dict mapping event type names to lists of channel numbers.
    """
    camera.inject_events(events)


def get_video_channels(host, port, username, password, ssl=False):
    """Fetch available video input channels from Hikvision device.

    This queries the ISAPI to discover available camera channels on
    NVRs and standalone cameras.

    Args:
        host: Device hostname or IP address.
        port: HTTP port number.
        username: Authentication username.
        password: Authentication password.
        ssl: Whether to use HTTPS (default False).

    Returns:
        List of VideoChannel objects.
    """
    protocol = "https" if ssl else "http"
    root_url = "{}://{}:{}".format(protocol, host, port)
    channels = []

    session = requests.Session()
    session.auth = HTTPDigestAuth(username, password)
    session.verify = ssl

    # Try different ISAPI endpoints for channel discovery
    urls = [
        '{}/ISAPI/System/Video/inputs/channels'.format(root_url),
        '{}/ISAPI/ContentMgmt/InputProxy/channels'.format(root_url),
    ]

    response = None
    for url in urls:
        try:
            response = session.get(url, timeout=CONNECT_TIMEOUT)
            if response.status_code == requests.codes.ok:
                break
        except requests.exceptions.RequestException:
            continue

    if response is None or response.status_code != requests.codes.ok:
        # Fall back to streaming channels endpoint
        try:
            response = session.get(
                '{}/ISAPI/Streaming/channels'.format(root_url),
                timeout=CONNECT_TIMEOUT
            )
        except requests.exceptions.RequestException:
            session.close()
            return channels

    if response is None or response.status_code != requests.codes.ok:
        _LOGGING.warning('Unable to fetch video channels from device')
        session.close()
        return channels

    try:
        tree = ET.fromstring(response.text)
    except ET.ParseError as err:
        _LOGGING.error('Failed to parse video channels XML: %s', err)
        session.close()
        return channels

    # Handle namespace
    namespace = ""
    root_tag = tree.tag
    if root_tag.startswith("{"):
        namespace = root_tag.split("}")[0] + "}"

    # Try to find VideoInputChannel elements
    channel_elements = tree.findall(".//{}VideoInputChannel".format(namespace))

    # If not found, try InputProxyChannel
    if not channel_elements:
        channel_elements = tree.findall(".//{}InputProxyChannel".format(namespace))

    # If still not found, try StreamingChannel
    if not channel_elements:
        channel_elements = tree.findall(".//{}StreamingChannel".format(namespace))
        # Streaming channels have different structure - extract unique channel IDs
        seen_channels = set()
        for elem in channel_elements:
            channel_id_elem = elem.find("{}id".format(namespace))
            if channel_id_elem is not None and channel_id_elem.text:
                try:
                    # Channel IDs are formatted as (channel * 100) + stream_type
                    full_id = int(channel_id_elem.text)
                    channel_num = full_id // 100
                    if channel_num > 0 and channel_num not in seen_channels:
                        seen_channels.add(channel_num)
                        name_elem = elem.find("{}channelName".format(namespace))
                        channel_name = (
                            name_elem.text
                            if name_elem is not None and name_elem.text
                            else "Channel {}".format(channel_num)
                        )
                        enabled_elem = elem.find("{}enabled".format(namespace))
                        enabled = (
                            enabled_elem.text.lower() == "true"
                            if enabled_elem is not None and enabled_elem.text
                            else True
                        )
                        channels.append(VideoChannel(
                            id=channel_num,
                            name=channel_name,
                            enabled=enabled
                        ))
                except ValueError:
                    continue
        session.close()
        return channels

    # Process VideoInputChannel or InputProxyChannel elements
    for elem in channel_elements:
        channel_id_elem = elem.find("{}id".format(namespace))
        if channel_id_elem is None or not channel_id_elem.text:
            continue

        try:
            channel_id = int(channel_id_elem.text)
        except ValueError:
            continue

        # Get channel name
        name_elem = elem.find("{}name".format(namespace))
        if name_elem is None or not name_elem.text:
            name_elem = elem.find("{}channelName".format(namespace))
        channel_name = (
            name_elem.text
            if name_elem is not None and name_elem.text
            else "Channel {}".format(channel_id)
        )

        # Check if channel is enabled
        enabled = True
        enabled_elem = elem.find("{}enabled".format(namespace))
        if enabled_elem is not None and enabled_elem.text:
            enabled = enabled_elem.text.lower() == "true"

        # For InputProxyChannel, also check online status
        online_elem = elem.find("{}online".format(namespace))
        if online_elem is not None and online_elem.text:
            enabled = enabled and online_elem.text.lower() == "true"

        channels.append(VideoChannel(
            id=channel_id,
            name=channel_name,
            enabled=enabled
        ))

    session.close()
    return channels
