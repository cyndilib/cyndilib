# cython: language_level=3
# distutils: language = c++

from libc.stdint cimport *

from .ndi_structs cimport (
    NDIlib_metadata_frame_t,
)

cdef extern from "Processing.NDI.Lib.File.Types.h" nogil:

    # // Shared video frame format values mirroring the sender format shape.
    enum NDIlib_file_video_frame_format_e:
        NDIlib_file_video_frame_format_interleaved
        NDIlib_file_video_frame_format_progressive
        NDIlib_file_video_frame_format_field_0
        NDIlib_file_video_frame_format_field_1
        # NDIlib_file_video_frame_format_max

    cdef struct NDIlib_file_video_track_format_t:
        bint is_high_quality
        int32_t xres
        int32_t yres
        int32_t frame_rate_n
        int32_t frame_rate_d
        uint32_t fourcc

        # // Scan type from the container (recorded files store it in the track header). Live recorder
        # // events report the source's declared format. For a probe of a file that predates scan-type
        # // storage the field keeps its zero-initialized value.
        NDIlib_file_video_frame_format_e frame_format_type

        # // Display aspect ratio of the full frame (e.g. 16/9 = 1.7778f). 0 = unknown: assume square
        # // pixels (xres/yres). Populated from the container for probes and from the source for live
        # // recorder events.
        float picture_aspect_ratio

    cdef struct NDIlib_file_source_format_t:

        # // Number of populated entries in video_tracks. Slot 0 is the primary full-bandwidth stream.
        # // Slot 1 is the proxy track when available; unknown tracks remain zero-initialized.
        uint32_t video_track_count
        NDIlib_file_video_track_format_t video_tracks[2]
        int32_t audio_sample_rate
        int32_t audio_no_channels
        int32_t audio_no_samples
        uint32_t audio_bit_depth
        uint32_t audio_fourcc
