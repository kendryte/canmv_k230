# aec_playrec.py
# 多线程播放和录制音频，录制时开启回声消除(AEC)、自动增益(AGC)和降噪(ANS)
# Play audio and record it at the same time with AEC, AGC and ANS enabled.
#
# K230 AEC limits / K230 AEC 限制:
#   - 16-bit mono input, at most 500 samples per frame
#     输入为16位单声道，每帧最多500个采样点
#   - the played (AO) frames are the echo reference only when each frame is at
#     most 1000 bytes, and should match the input frame
#     播放(AO)帧不超过1000字节时才会作为回声参考，且应与输入帧一致
#   - AGC supports 8000/16000/32000/48000 Hz
#     AGC 支持 8000/16000/32000/48000 Hz
# So this demo plays and records 16 kHz mono with 10 ms frames (160 samples,
# 320 bytes). PLAY_FILE should be a 16-bit mono WAV at AEC_RATE; if it is missing
# or has another format, a test tone is generated into TONE_FILE and played
# instead (PLAY_FILE is left unchanged).
# 因此本示例以16 kHz单声道、10 ms帧(160个采样点，320字节)播放和录制。PLAY_FILE应为
# AEC_RATE的16位单声道WAV；若文件不存在或格式不符，则生成测试音频到TONE_FILE并播放
# (不会修改PLAY_FILE)。

import os
import _thread
import math
import array
from media.media import *
from media.pyaudio import *
import media.wave as wave
import time

# 全局PyAudio实例
global_p = None
stop_flag = False        # 线程停止信号
play_complete = False    # 播放完成标志
play_thread_done = False # 播放线程是否结束
record_thread_done = False # 录制线程是否结束
play_thread_error = None
record_thread_error = None

AEC_RATE = 16000         # 采样率 / sample rate (Hz)
AEC_CHANNELS = 1         # 单声道 / mono
DIV = 100                # 每秒帧数: 16000 // 100 = 160 采样点 (10 ms) / frames per second
TONE_SECONDS = 5         # 生成的测试音频时长 / length of the generated test tone
TONE_FILE = '/data/aec_tone_16k.wav' # 生成的测试音频 / generated test tone

def exit_check():
    try:
        os.exitpoint()
    except KeyboardInterrupt as e:
        print("User stopped: ", e)
        return True
    return False

def init_global_pyaudio():
    """初始化全局PyAudio实例"""
    global global_p
    if global_p is None:
        global_p = PyAudio()

def terminate_global_pyaudio():
    """终止全局PyAudio实例"""
    global global_p
    if global_p is not None:
        global_p.terminate()
        global_p = None

def get_wav_duration(wf):
    """从WAV文件元数据计算播放时长（秒）"""
    nframes = wf.get_frames()
    framerate = wf.get_framerate()
    if framerate > 0:
        return nframes / framerate
    return 0

def generate_tone_wav(filename, rate, seconds):
    """生成16位单声道测试音频：每秒交替 500 Hz / 1000 Hz 音调
    Write a 16-bit mono test tone: 500 Hz and 1000 Hz, alternating each second.
    """
    wf = wave.open(filename, 'wb')
    try:
        wf.set_channels(1)
        wf.set_sampwidth(2)
        wf.set_framerate(rate)
        for sec in range(seconds):
            freq = 500 if sec % 2 == 0 else 1000
            period = rate // freq
            one = array.array('h', [int(8000 * math.sin(2 * math.pi * i / period))
                                    for i in range(period)])
            wf.write_frames_raw(bytes(one) * (rate // period))
    finally:
        wf.close()

def open_play_wav(filename):
    """打开播放文件；格式不适合AEC时生成并打开测试音频
    Open the playback WAV; if it does not fit AEC, generate and open TONE_FILE.
    """
    try:
        wf = wave.open(filename, 'rb')
    except Exception as e:
        wf = None
        reason = "cannot open (%s)" % e
    if wf is not None:
        if (wf.get_channels() == AEC_CHANNELS and wf.get_sampwidth() == 2
                and wf.get_framerate() == AEC_RATE):
            return wf
        reason = "%d Hz, %d channel(s), %d-bit" % (
            wf.get_framerate(), wf.get_channels(), wf.get_sampwidth() * 8)
        wf.close()
    print(f"{filename}: {reason}; AEC needs {AEC_RATE} Hz mono 16-bit")
    print(f"Generating a {TONE_SECONDS}s test tone: {TONE_FILE}")
    generate_tone_wav(TONE_FILE, AEC_RATE, TONE_SECONDS)
    return wave.open(TONE_FILE, 'rb')

def play_thread_func(stream, wf):
    """播放线程函数"""
    global stop_flag, play_complete, play_thread_done, play_thread_error
    try:
        CHUNK = int(wf.get_framerate() / DIV)
        data = wf.read_frames(CHUNK)

        while data and not stop_flag and not exit_check():
            stream.write(data)
            data = wf.read_frames(CHUNK)

        play_complete = True
        print("Playback completed (end of file)")

    except BaseException as e:
        play_thread_error = e
        play_complete = True
        stop_flag = True
    finally:
        # 释放资源
        if stream:
            try: stream.stop_stream(); stream.close()
            except: pass
        if wf:
            try: wf.close()
            except: pass
        # 标记播放线程结束
        play_thread_done = True
        print("Playback thread finished")

def record_thread_func(stream, filename, duration, channels, rate):
    """按时间录制，逐块写入WAV，避免在内存中缓存整段音频。"""
    global stop_flag, record_thread_done, record_thread_error
    wf = None
    recorded_bytes = 0

    try:
        sample_width = global_p.get_sample_size(paInt16)
        start_time = time.time()
        while (time.time() - start_time) < duration:
            if stop_flag or exit_check():
                break
            data = stream.read(block=False)
            if data:
                if wf is None:
                    wf = wave.open(filename, 'wb')
                    wf.set_channels(channels)
                    wf.set_sampwidth(sample_width)
                    wf.set_framerate(rate)
                    print(f"Recording to {filename} ...")
                # close() patches the WAV header once with the actual data size.
                wf.write_frames_raw(data)
                recorded_bytes += len(data)
            else:
                time.sleep(0.01)

    except BaseException as e:
        record_thread_error = e
        stop_flag = True
    finally:
        # 释放资源
        if stream:
            try: stream.stop_stream(); stream.close()
            except: pass
        # 完成WAV文件头，即使录制或写入失败也关闭文件。
        if wf is not None:
            try:
                wf.close()
            except BaseException as e:
                print(f"Save failed: {e}")
                if record_thread_error is None:
                    record_thread_error = e
                stop_flag = True
        if record_thread_error is None:
            if recorded_bytes:
                recorded_duration = recorded_bytes / (channels * sample_width * rate)
                print(f"Recorded to {filename} (duration: {recorded_duration:.2f}s)")
            else:
                print("No audio recorded")
        # 标记录制线程结束
        record_thread_done = True
        print("Recording thread finished")

def play_and_record(play_filename, record_filename, duration):
    global stop_flag, play_complete, play_thread_done, record_thread_done
    global play_thread_error, record_thread_error
    stop_flag = False
    play_complete = False
    play_thread_done = False
    record_thread_done = False
    play_thread_error = None
    record_thread_error = None

    play_stream = None
    record_stream = None
    wf_play = None

    try:
        init_global_pyaudio()

        wf_play = open_play_wav(play_filename)
        channels = AEC_CHANNELS
        rate = AEC_RATE
        wav_duration = get_wav_duration(wf_play)
        actual_duration = max(duration, wav_duration)
        print(f"AEC config: {rate} Hz, {channels} channel(s), {rate // DIV} samples per frame")
        print(f"WAV duration: {wav_duration:.2f}s, record duration: {actual_duration:.2f}s")

        play_stream = global_p.open(
            format=paInt16,
            channels=channels,
            rate=rate,
            output=True,
            frames_per_buffer=rate//DIV
        )
        play_stream.volume(vol=85)
        print(f"Play volume: {play_stream.volume()}")

        record_stream = global_p.open(
            format=paInt16,
            channels=channels,
            rate=rate,
            input=True,
            frames_per_buffer=rate//DIV
        )
        record_stream.volume(70, LEFT)
        record_stream.volume(85, RIGHT)
        record_stream.enable_audio3a(AUDIO_3A_ENABLE_AEC | AUDIO_3A_ENABLE_AGC | AUDIO_3A_ENABLE_ANS)
        print(f"Record volume: {record_stream.volume()}")

        _thread.start_new_thread(play_thread_func, (play_stream, wf_play))
        _thread.start_new_thread(record_thread_func, (record_stream, record_filename, actual_duration, channels, rate))

        start_time = time.time()
        while True:
            if stop_flag or (time.time() - start_time >= actual_duration) or exit_check():
                stop_flag = True
                break
            time.sleep(0.1)

        print("Waiting for threads to exit...")
        timeout = time.time() + 10
        thread_wait_timed_out = False
        while not (play_thread_done and record_thread_done):
            if time.time() > timeout:
                stop_flag = True
                thread_wait_timed_out = True
                break
            time.sleep(0.1)

        if thread_wait_timed_out:
            raise RuntimeError("audio thread wait timeout")
        if play_thread_error is not None:
            raise play_thread_error
        if record_thread_error is not None:
            raise record_thread_error

    except Exception as e:
        print(f"Error: {e}")
        stop_flag = True  # 异常时立即停止线程
        raise
    finally:
        if play_stream:
            try: play_stream.stop_stream(); play_stream.close()
            except: pass
        if record_stream:
            try: record_stream.stop_stream(); record_stream.close()
            except: pass
        if wf_play:
            try: wf_play.close()
            except: pass
        # 终止PyAudio
        terminate_global_pyaudio()
        print("All resources released")

if __name__ == "__main__":
    os.exitpoint(os.EXITPOINT_ENABLE)
    print("AEC play and record start")
    PLAY_FILE = TONE_FILE # 16 kHz mono 16-bit WAV; a test tone is generated if missing
    RECORD_FILE = '/data/record.wav'
    DURATION = 30
    play_and_record(PLAY_FILE, RECORD_FILE, DURATION)
    print("AEC play and record done")
