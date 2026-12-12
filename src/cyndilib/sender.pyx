# cython: language_level=3
# distutils: language = c++

from libc.math cimport lround
import warnings

from .discovery import (
    DiscoveryServerNotFoundError,
    SendAdvertiserSettings,
    SendAdvertiserSettingsFull,
)
from .discovery.settings import DEFAULT_SEND_ADVERTISER_SETTINGS


__all__ = ('Sender',)



cdef int _close_sender(
    NDIlib_send_advertiser_instance_t send_advertiser_instance,
    NDIlib_send_instance_t ptr
) except -1 nogil:
    """Close the sender and its advertiser if they exist

    This is a helper function to properly close the sender and its advertiser.
    The arguments passed may be NULL if the sender or advertiser does not exist.
    """
    if send_advertiser_instance is not NULL:
        if ptr is not NULL:
            NDIlib_send_advertiser_del_sender(send_advertiser_instance, ptr)
        NDIlib_send_advertiser_destroy(send_advertiser_instance)
    if ptr is not NULL:
        NDIlib_send_destroy(ptr)
    return 0


cdef class Sender:
    """Sends video and audio streams

    Arguments:
        ndi_name (str): The |NDI| source name to use
        ndi_groups (str): The |NDI| groups to use.
            If empty, the default groups will be used.
        clock_video (bool): Setting for the :attr:`clock_video` attribute.
            True if the video frames should clock themselves.
        clock_audio (bool): Setting for the :attr:`clock_audio` attribute.
            True if the audio frames should clock themselves.
        discovery (SendAdvertiserSettings, optional): Settings for the
            :term:`Send Advertiser` API.

    .. versionchanged:: 0.1.4
        Added support for the :term:`Send Advertiser` API.

    Attributes:
        ndi_name (str): The |NDI| source name to use
        source (Source): A source object representing the sender
        video_frame (VideoSendFrame):
        audio_frame (AudioSendFrame):
        metadata_frame (MetadataSendFrame):
        clock_video (bool): True if the video frames should clock themselves.
            If False, no rate limiting will be applied to keep within the
            desired frame rate
        clock_audio (bool): True if the audio frames should clock themselves.
            If False, no rate limiting will be applied to keep within the
            desired frame rate

    """
    def __cinit__(self, *args, **kwargs):
        self.advertiser_settings.enabled = False
        self.advertiser_settings.use_default_url_address = True
        self.advertiser_settings.allow_monitoring = True
        self.advertiser_settings.url_address = b''
        self.advertiser_instance = NULL
        self.ptr = NULL
        self.send_create.p_ndi_name = b''
        self.send_create.p_groups = NULL
        self.send_create.clock_video = True
        self.send_create.clock_audio = True
        self.source_ptr = NULL
        self.has_video_frame = False
        self.has_audio_frame = False
        # self.has_metadata_frame = False
        self.video_frame = None
        self.audio_frame = None
        # self.metadata_frame = None
        self.last_async_sender = NULL

    def __init__(
        self,
        str ndi_name,
        str ndi_groups='',
        bint clock_video=True,
        bint clock_audio=True,
        discovery: SendAdvertiserSettings | None = None,
    ):
        self.ndi_name = ndi_name
        self.ndi_groups = ndi_groups
        self._b_ndi_name = ndi_name.encode()
        self._b_ndi_groups = ndi_groups.encode()
        self.clock_video = clock_video
        self.clock_audio = clock_audio

        # Begin with the default advertiser settings and update with any provided discovery settings.
        py_advertiser_settings = DEFAULT_SEND_ADVERTISER_SETTINGS.copy()
        if discovery is not None:
            py_advertiser_settings.update(discovery)

        self.advertiser_settings.enabled = py_advertiser_settings['enabled']
        self.advertiser_settings.use_default_url_address = py_advertiser_settings['use_default_url_address']
        self.advertiser_settings.allow_monitoring = py_advertiser_settings['allow_monitoring']

        # Store the URL address as a bytes object so the reference remains valid.
        # Then it can be safely assigned to the advertiser settings struct.
        self._b_advertiser_url_address = py_advertiser_settings['url_address'].encode()
        self.advertiser_settings.url_address = self._b_advertiser_url_address
        self.advertiser_create.p_url_address = self.advertiser_settings.url_address

        self.metadata_frame = MetadataSendFrame('')
        self.source = None
        self.send_create.p_ndi_name = self._b_ndi_name
        if self._b_ndi_groups:
            self.send_create.p_groups = self._b_ndi_groups


    def __dealloc__(self):
        cdef NDIlib_send_advertiser_instance_t advertiser_instance = self.advertiser_instance
        cdef NDIlib_send_instance_t ptr = self.ptr
        self.advertiser_instance = NULL
        self.ptr = NULL
        _close_sender(advertiser_instance, ptr)
        self.audio_frame = None
        self.video_frame = None

    @property
    def name(self):
        """The current name of the source

        This may be different than what was supplied during initialization
        """
        if self.source is not None:
            return self.source.name
        return self.ndi_name

    @property
    def program_tally(self):
        """The current program tally state of the sender
        """
        if self.source is not None:
            return self.source.tally.on_program
        return False

    @property
    def preview_tally(self):
        """The current preview tally state of the sender
        """
        if self.source is not None:
            return self.source.tally.on_preview
        return False

    @property
    def has_any_frame(self):
        return self.has_video_frame or self.has_audio_frame

    def get_advertiser_settings(self) -> SendAdvertiserSettingsFull:
        """Get the advertiser settings for the sender

        .. versionadded:: 0.1.4
        """
        return SendAdvertiserSettingsFull(
            enabled=self.advertiser_settings.enabled,
            use_default_url_address=self.advertiser_settings.use_default_url_address,
            url_address=self.advertiser_settings.url_address.decode(),
            allow_monitoring=self.advertiser_settings.allow_monitoring,
        )

    def open(self):
        """Open the sender
        """
        self._open()

    def close(self):
        """Close the sender and free all resources
        """
        self._close()

    def __enter__(self):
        self._open()
        return self

    def __exit__(self, *args):
        self._close()

    cdef int _open(self) except -1:
        if self._running:
            return 0
        if not self.has_video_frame and not self.has_audio_frame:
            raise_exception('Cannot start sender. No frame objects')
        self._running = True
        cdef NDIlib_send_advertiser_instance_t advertiser_instance
        cdef NDIlib_send_instance_t ptr
        cdef void* source_ptr
        try:
            if self.has_video_frame:
                self.video_frame._set_sender_status(True)
            if self.has_audio_frame:
                self.audio_frame._set_sender_status(True)
            self.send_create.clock_video = self.clock_video
            self.send_create.clock_audio = self.clock_audio
            self.ptr = NDIlib_send_create(&(self.send_create))
            if self.ptr is NULL:
                raise_mem_err()
            if self.advertiser_settings.enabled:
                if self.advertiser_settings.use_default_url_address:
                    self.advertiser_instance = NDIlib_send_advertiser_create()
                else:
                    self.advertiser_instance = NDIlib_send_advertiser_create(&(self.advertiser_create))
                if self.advertiser_instance is NULL:
                    warnings.warn(
                        "The sender advertiser failed to create. Please configure the connection to the NDI discovery server.",
                        DiscoveryServerNotFoundError
                    )
                else:
                    NDIlib_send_advertiser_add_sender(
                        self.advertiser_instance,
                        self.ptr,
                        allow_monitoring=self.advertiser_settings.allow_monitoring,
                    )

            # Cast from void* to avoid clang "const" compile errors
            source_ptr = <void*>NDIlib_send_get_source_name(self.ptr)
            self.source_ptr = <NDIlib_source_t*>source_ptr
            assert self.source_ptr is not NULL
            self.source = Source.create_no_parent(self.source_ptr)
        except Exception as exc:
            print('caught exc: ', exc)
            self._running = False
            ptr = self.ptr
            advertiser_instance = self.advertiser_instance
            self.advertiser_instance = NULL
            self.ptr = NULL
            _close_sender(advertiser_instance, ptr)
            self.video_frame._destroy()
            self.video_frame._set_sender_status(False)
            self.audio_frame._destroy()
            self.audio_frame._set_sender_status(False)
            raise
        return 0

    cdef int _close(self) except -1:
        if not self._running:
            return 0
        self._running = False
        cdef NDIlib_send_advertiser_instance_t advertiser_instance = self.advertiser_instance
        cdef NDIlib_send_instance_t ptr = self.ptr
        self.advertiser_instance = NULL
        self.ptr = NULL
        if ptr is not NULL:
            NDIlib_send_send_video_async_v2(ptr, NULL)
            self._clear_async_video_status()
        _close_sender(advertiser_instance, ptr)
        if self.has_video_frame:
            self.video_frame._destroy()
            self.video_frame._set_sender_status(False)
        if self.has_audio_frame:
            self.audio_frame._destroy()
            self.audio_frame._set_sender_status(False)
        return 0

    cpdef set_video_frame(self, VideoSendFrame vf):
        """Set the :attr:`video_frame`
        """
        if self._running:
            raise Exception('Cannot add frame while sender is open')
        self.video_frame = vf
        self.has_video_frame = vf is not None

    cpdef set_audio_frame(self, AudioSendFrame af):
        """Set the :attr:`audio_frame`
        """
        if self._running:
            raise Exception('Cannot add frame while sender is open')
        self.audio_frame = af
        self.has_audio_frame = af is not None

    cdef bint _check_running(self) except -1 nogil:
        if not self._running:
            return False
        if self.ptr is NULL:
            raise_exception('ptr is NULL')
        return True

    cdef bint _check_running_noexcept(self) noexcept nogil:
        if self.ptr is NULL:
            return False
        return self._running

    cdef void _set_async_video_sender(self, VideoSendFrame_item_s* item) noexcept nogil:
        self._clear_async_video_status()
        self.last_async_sender = item

    cdef void _clear_async_video_status(self) noexcept nogil:
        cdef VideoSendFrame_item_s* item = self.last_async_sender
        if item is NULL:
            return
        self.last_async_sender = NULL
        self.video_frame._on_sender_write(item)

    def write_video_and_audio(self, cnp.uint8_t[:] video_data, cnp.float32_t[:,:] audio_data):
        """Write and send the given video and audio data

        The video data will be sent asynchronously (as described in
        :meth:`write_video_async`).

        Arguments:
            video_data: A 1-d array or memoryview of unsigned 8-bit integers
                formatted as described in :class:`.wrapper.ndi_structs.FourCC`
            audio_data: A 2-d array or memoryview of 32-bit floats with shape
                ``(num_channels, num_samples)``

        """
        return self._write_video_and_audio(video_data, audio_data)

    cdef bint _write_video_and_audio(
        self,
        cnp.uint8_t[:] video_data,
        cnp.float32_t[:,:] audio_data,
    ) except -1:
        if not self._check_running():
            return False
        cdef VideoSendFrame_item_s* vid_item
        cdef AudioSendFrame_item_s* aud_item
        cdef NDIlib_video_frame_v2_t* vid_ptr = self.video_frame.ptr
        cdef NDIlib_audio_frame_v3_t aud_send_frame
        cdef bint vid_result = True, aud_result = True

        vid_item = self.video_frame._prepare_buffer_write()
        aud_item = self.audio_frame._prepare_buffer_write()
        self.audio_frame._set_shape_from_memview(aud_item, audio_data)
        cdef Py_ssize_t* outer_shape = self.audio_frame.send_status.data.shape
        cdef cnp.uint8_t[:] vid_memview = self.video_frame
        cdef cnp.float32_t[:,:] aud_memview = self.audio_frame

        vid_result = vid_item is not NULL
        aud_result = aud_item is not NULL
        if not vid_result or not aud_result:
            raise_exception('send_status is NULL')


        with nogil:
            aud_memview[...] = audio_data
            self.audio_frame._set_buffer_write_complete(aud_item)
            vid_memview[...] = video_data
            self.video_frame._set_buffer_write_complete(vid_item)

            audio_frame_copy(aud_item.frame_ptr, &aud_send_frame)
            aud_send_frame.p_data = <uint8_t*>aud_item.frame_ptr.p_data
            NDIlib_send_send_audio_v3(self.ptr, &aud_send_frame)
            self._clear_async_video_status()
            self.audio_frame._on_sender_write(aud_item)

            vid_ptr.p_data = vid_item.frame_ptr.p_data
            NDIlib_send_send_video_async_v2(self.ptr, vid_ptr)
            self._set_async_video_sender(vid_item)

        return vid_result and aud_result

    def write_video(self, cnp.uint8_t[:] data):
        """Write the given video data and send it

        Arguments:
            data: A 1-d array or memoryview of unsigned 8-bit integers
                formatted as described in :class:`.wrapper.ndi_structs.FourCC`
        """
        return self._write_video(data)

    cdef bint _write_video(self, cnp.uint8_t[:] data) except -1:
        if not self._check_running():
            return False
        cdef NDIlib_video_frame_v2_t* vid_ptr = self.video_frame.ptr
        cdef VideoSendFrame_item_s* item = self.video_frame._prepare_buffer_write()
        cdef cnp.uint8_t[:] vid_memview = self.video_frame

        with nogil:
            vid_memview[...] = data
            self.video_frame._set_buffer_write_complete(item)
            item.frame_ptr.p_metadata = vid_ptr.p_metadata
            NDIlib_send_send_video_v2(self.ptr, item.frame_ptr)
            self._clear_async_video_status()
            self.video_frame._on_sender_write(item)
        return True

    def write_video_async(self, cnp.uint8_t[:] data):
        """Write the given video data and send it asynchronously

        This call will return immediately and the required operations on the
        data will be handled separately by the |NDI| library.

        .. note::

            This is not an :keyword:`async def` function. In this context,
            "async" only describes how the |NDI| library handles processing
            and syncronization.

        Arguments:
            data: A 1-d array or memoryview of unsigned 8-bit integers
                formatted as described in :class:`.wrapper.ndi_structs.FourCC`

        """
        return self._write_video_async(data)

    cdef bint _write_video_async(self, cnp.uint8_t[:] data) except -1:
        if not self._check_running():
            return False
        cdef NDIlib_video_frame_v2_t* vid_ptr = self.video_frame.ptr
        cdef VideoSendFrame_item_s* item = self.video_frame._prepare_buffer_write()
        cdef cnp.uint8_t[:] vid_memview = self.video_frame

        with nogil:
            vid_memview[...] = data
            self.video_frame._set_buffer_write_complete(item)
            item.frame_ptr.p_metadata = vid_ptr.p_metadata
            NDIlib_send_send_video_async_v2(self.ptr, item.frame_ptr)
            self._set_async_video_sender(item)
        return True

    def send_video(self):
        """Send a frame of video data (if available) that was previously
        written to the :attr:`video_frame` using its
        :meth:`~.video_frame.VideoSendFrame.write_data` method.

        .. note::

            This method is available for flexibility, but using the
            :meth:`write_video` or :meth:`write_video_async` methods
            may be more desirable as the video data will be buffered and
            sent with a single method call.

        """
        return self._send_video()

    def send_video_async(self):
        """Send a frame of video data as described in :meth:`send_video`
        asynchronously

        This call will return immediately and the required operations on the
        data will be handled separately by the |NDI| library.

        .. note::

            This method is available for flexibility, but using the
            :meth:`write_video` or :meth:`write_video_async` methods
            may be more desirable as the video data will be buffered and
            sent with a single method call.

        .. note::

            This is not an :keyword:`async def` function. In this context,
            "async" only describes how the |NDI| library handles processing
            and syncronization.

        """
        return self._send_video_async()

    cdef bint _send_video(self) noexcept nogil:
        if not self._check_running_noexcept():
            return False
        if not self.video_frame._send_frame_available():
            return False
        # Use noexcept version since availability was just checked
        cdef VideoSendFrame_item_s* item = self.video_frame._get_send_frame_noexcept()
        NDIlib_send_send_video_v2(self.ptr, item.frame_ptr)
        self._clear_async_video_status()
        self.video_frame._on_sender_write(item)
        return True

    cdef bint _send_video_async(self) noexcept nogil:
        if not self._check_running_noexcept():
            return False
        if not self.video_frame._send_frame_available():
            return False
        # Use noexcept version since availability was just checked
        cdef VideoSendFrame_item_s* item = self.video_frame._get_send_frame_noexcept()
        NDIlib_send_send_video_async_v2(self.ptr, item.frame_ptr)
        self._set_async_video_sender(item)
        return True

    def write_audio(self, cnp.float32_t[:,:] data):
        """Write the given audio data and send it

        Arguments:
            data: A 2-d array or memoryview of 32-bit floats with shape
                ``(num_channels, num_samples)``
        """
        return self._write_audio(data)

    cdef bint _write_audio(self, cnp.float32_t[:,:] data) except -1:
        if not self._check_running():
            return False
        cdef AudioSendFrame_item_s* item = self.audio_frame._prepare_buffer_write()
        self.audio_frame._set_shape_from_memview(item, data)
        cdef cnp.float32_t[:,:] aud_memview = self.audio_frame
        cdef NDIlib_audio_frame_v3_t send_frame

        with nogil:
            audio_frame_copy(item.frame_ptr, &send_frame)
            aud_memview[...] = data
            self.audio_frame._set_buffer_write_complete(item)
            send_frame.p_data = <uint8_t*>item.frame_ptr.p_data
            NDIlib_send_send_audio_v3(self.ptr, &send_frame)
            self._clear_async_video_status()
            self.audio_frame._on_sender_write(item)
        return True

    def send_audio(self):
        """Send audio data (if available) that was previously
        written to the :attr:`audio_frame` using its
        :meth:`~.audio_frame.AudioSendFrame.write_data` method.

        .. note::

            This method is available for flexibility, but using the
            :meth:`write_audio` or :meth:`write_audio_async` methods
            may be more desirable as the audio data will be buffered and
            sent with a single method call.

        """
        return self._send_audio()

    cdef bint _send_audio(self) noexcept nogil:
        if not self._check_running_noexcept():
            return False
        if not self.audio_frame._send_frame_available():
            return False
        # Use noexcept version since availability was just checked
        cdef AudioSendFrame_item_s* item = self.audio_frame._get_send_frame_noexcept()
        NDIlib_send_send_audio_v3(self.ptr, item.frame_ptr)
        self._clear_async_video_status()
        self.audio_frame._on_sender_write(item)
        return True

    def send_metadata(self, str tag, dict attrs):
        return self._send_metadata(tag, attrs)

    cdef bint _send_metadata(self, str tag, dict attrs) except -1:
        self.metadata_frame._clear()
        self.metadata_frame.tag = tag
        self.metadata_frame.attrs.update(attrs)
        return self._send_metadata_frame(self.metadata_frame)

    def send_metadata_frame(self, MetadataSendFrame mf):
        return self._send_metadata_frame(mf)

    cdef bint _send_metadata_frame(self, MetadataSendFrame mf) except -1:
        if not self._check_running():
            return False
        if not mf._serialize():
            return False
        NDIlib_send_send_metadata(self.ptr, mf.ptr)
        self._clear_async_video_status()
        return True

    def get_num_connections(self, double timeout):
        """Get the current number of receivers connected to this source

        This can be used to avoid even rendering when nothing is connected.

        If you specify a timeout that is not 0, this method will block for
        the given amount of time (in seconds) until there are connections
        (or the timeout was reached).
        """
        cdef uint32_t timeout_ms = lround(timeout * 1000)
        return self._get_num_connections(timeout_ms)

    cdef int _get_num_connections(self, uint32_t timeout_ms) except? -1 nogil:
        return NDIlib_send_get_no_connections(self.ptr, timeout_ms)

    def update_tally(self, double timeout):
        """Request an update on the current tally state

        The tally state will then be reflected on the
        :attr:`~.finder.Source.program_tally` and
        :attr:`~.finder.Source.preview_tally` attributes of the :attr:`source`.

        If *timeout* is non-zero, this method will block for the
        given amount of time (in seconds) until a change in tally state
        (or the timeout was reached).
        """
        cdef uint32_t timeout_ms = lround(timeout * 1000)
        return self._update_tally(timeout_ms)

    cdef bint _update_tally(self, uint32_t timeout_ms) except -1 nogil:
        if not self._check_running():
            self.source.tally.on_program = False
            self.source.tally.on_preview = False
            return False
        cdef NDIlib_tally_t* tally = &(self.source.tally)
        cdef bint pgm = tally.on_program, pvw = tally.on_preview
        NDIlib_send_get_tally(self.ptr, tally, timeout_ms)
        cdef bint changed = pgm is not tally.on_program or pvw is not tally.on_preview
        return changed
