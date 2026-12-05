import pytest

from cyndilib import Receiver


def test_receiver_av_delay() -> None:
    """Test setting and getting AV delays
    """
    receiver = Receiver()

    # Initial delays should be 0
    expected_audio_delay = 0
    expected_video_delay = 0
    audio_delay, video_delay = receiver.get_av_delay()
    assert audio_delay == expected_audio_delay
    assert video_delay == expected_video_delay


    # Set video delay only (audio stays the same)
    expected_video_delay = 50
    audio_changed, video_changed = receiver.set_av_delay(video=expected_video_delay)
    assert not audio_changed
    assert video_changed
    audio_delay, video_delay = receiver.get_av_delay()
    assert audio_delay == expected_audio_delay
    assert video_delay == expected_video_delay

    # Set audio delay only (video stays the same)
    expected_audio_delay = 30
    audio_changed, video_changed = receiver.set_av_delay(audio=expected_audio_delay)
    assert audio_changed
    assert not video_changed
    audio_delay, video_delay = receiver.get_av_delay()
    assert audio_delay == expected_audio_delay
    assert video_delay == expected_video_delay

    # Set no delays (None skips)
    audio_changed, video_changed = receiver.set_av_delay(audio=None, video=None)
    assert not audio_changed
    assert not video_changed
    audio_delay, video_delay = receiver.get_av_delay()
    assert audio_delay == expected_audio_delay
    assert video_delay == expected_video_delay

    # Set both delays
    expected_audio_delay = 20
    expected_video_delay = 40
    audio_changed, video_changed = receiver.set_av_delay(
        audio=expected_audio_delay,
        video=expected_video_delay,
    )
    assert audio_changed and video_changed
    audio_delay, video_delay = receiver.get_av_delay()
    assert audio_delay == expected_audio_delay
    assert video_delay == expected_video_delay


def test_receiver_av_delay_clamping() -> None:
    """Test AV delay clamping by the SDK
    """
    receiver = Receiver()

    # Values above 2000 get clamped to 2000
    audio_changed, video_changed = receiver.set_av_delay(audio=3000, video=3000)
    assert audio_changed and video_changed
    audio_delay, video_delay = receiver.get_av_delay()
    assert audio_delay == 2000
    assert video_delay == 2000

    # Negative values get clamped to 0
    audio_changed, video_changed = receiver.set_av_delay(audio=-10, video=-20)
    assert audio_changed and video_changed
    audio_delay, video_delay = receiver.get_av_delay()
    assert audio_delay == 0
    assert video_delay == 0


def test_receiver_av_delay_kw_only_args() -> None:
    """Test that AV delay requires keyword arguments
    """
    receiver = Receiver()
    with pytest.raises(TypeError):
        receiver.set_av_delay(100)      # type: ignore
    with pytest.raises(TypeError):
        receiver.set_av_delay(10, 20)   # type: ignore
    receiver.set_av_delay()
