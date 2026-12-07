# cython: language_level=3
# distutils: language = c++
# distutils: include_dirs=DISTUTILS_INCLUDE_DIRS

from libc.stdint cimport int64_t
from cyndilib.wrapper.ndi_file_recorder cimport (
    NDIlib_file_timecode_from_hms,
    NDIlib_file_recorder_event_t,
    NDIlib_file_recorder_event_path_max_size,
    NDIlib_file_recorder_event_message_max_size,
    NDIlib_file_recorder_event_source_format_max_size,
)
from cyndilib.wrapper.ndi_file_player cimport (
    NDIlib_file_player_event_t,
    NDIlib_file_player_event_path_max_size,
    NDIlib_file_player_event_message_max_size,
)


def timecode_from_hms(int64_t hours, int64_t minutes, int64_t seconds):
    cdef int64_t result
    with nogil:
        result = NDIlib_file_timecode_from_hms(hours, minutes, seconds)
    return result


def event_array_sizes_match():
    cdef NDIlib_file_recorder_event_t recorder
    cdef NDIlib_file_player_event_t player
    cdef char recorder_path[NDIlib_file_recorder_event_path_max_size]
    cdef char recorder_message[NDIlib_file_recorder_event_message_max_size]
    cdef char recorder_format[NDIlib_file_recorder_event_source_format_max_size]
    cdef char player_path[NDIlib_file_player_event_path_max_size]
    cdef char player_message[NDIlib_file_player_event_message_max_size]
    return (
        sizeof(recorder_path) == sizeof(recorder.p_path)
        and sizeof(recorder_message) == sizeof(recorder.p_message)
        and sizeof(recorder_format) == sizeof(recorder.source_format)
        and sizeof(player_path) == sizeof(player.p_path)
        and sizeof(player_message) == sizeof(player.p_message)
    )
