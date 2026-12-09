import os
import time
import uctypes
from mpp.vdec import *
from mpp.sys import *
from mpp.payload_struct import *
from mpp.vdec_struct import *
from media.media import *

# MAX_WIDTH = 1088
# MAX_HEIGHT = 1920
MAX_WIDTH = 1920
MAX_HEIGHT = 1088
STREAM_BUF_SIZE = MAX_WIDTH*MAX_HEIGHT
FRAME_BUF_SIZE = MAX_WIDTH*MAX_HEIGHT*2
INPUT_BUF_CNT = 4
OUTPUT_BUF_CNT = 6

# Signed 32-bit K_DEF_ERR(K_ID_VDEC=10, K_ERR_LEVEL_ERROR=4, errid) masked to u32.
_K_ERR_VDEC_BUF_FULL = 0xA00A800F
_K_ERR_VDEC_BUSY = 0xA00A8012

class Decoder:
    input_pool_id = [-1 for i in range(0,VDEC_MAX_CHN_NUMS)]
    output_pool_id = [-1 for i in range(0,VDEC_MAX_CHN_NUMS)]
    chns_enable = [0 for i in range(0,VDEC_MAX_CHN_NUMS)]
    input_buf_cnt = INPUT_BUF_CNT
    output_buf_cnt = OUTPUT_BUF_CNT
    input_buf_size = STREAM_BUF_SIZE
    output_buf_size = FRAME_BUF_SIZE

    @classmethod
    def vb_create_pool(cls,chn):
        """Create a video buffer pool.
        Args:
            chn: Media channel number.
        """
        pool_config = k_vb_pool_config()
        pool_config.blk_cnt = cls.input_buf_cnt
        pool_config.blk_size = cls.input_buf_size
        pool_config.mode = VB_REMAP_MODE_NOCACHE
        cls.input_pool_id[chn] = kd_mpi_vb_create_pool(pool_config)
        print("input_pool_id:%d,input_pool_size:%d,input_pool_cnt:%d" % (cls.input_pool_id[chn],cls.input_buf_size,cls.input_buf_cnt))

        pool_config.blk_cnt = cls.output_buf_cnt
        pool_config.blk_size = cls.output_buf_size
        pool_config.mode = VB_REMAP_MODE_NOCACHE
        cls.output_pool_id[chn] = kd_mpi_vb_create_pool(pool_config)
        print("output_pool_id:%d,output_pool_size:%d,output_pool_cnt:%d" % (cls.output_pool_id[chn],cls.output_buf_size,cls.output_buf_cnt))

    @classmethod
    def vb_pool_config(cls,input_buf_cnt,output_buf_cnt,input_buf_size = STREAM_BUF_SIZE, output_buf_size = FRAME_BUF_SIZE):
        """Configure video buffer pools.
        Args:
            input_buf_cnt: Value for input_buf_cnt.
            output_buf_cnt: Value for output_buf_cnt.
            input_buf_size: Value for input_buf_size.
            output_buf_size: Value for output_buf_size.
        """
        cls.input_buf_cnt = input_buf_cnt
        cls.output_buf_cnt = output_buf_cnt
        cls.input_buf_size = input_buf_size
        cls.output_buf_size = output_buf_size

    @classmethod
    def vb_destory_pool(cls, chn):
        """Destroy a video buffer pool.
        Args:
            chn: Media channel number.
        """
        print("destory_pool input ", cls.input_pool_id[chn])
        kd_mpi_vb_destory_pool(cls.input_pool_id[chn])
        print("destory_pool output ", cls.output_pool_id[chn])
        kd_mpi_vb_destory_pool(cls.output_pool_id[chn])

    @classmethod
    def get_free_chn_index(cls):
        """Return an available media channel index.
        """
        for i in cls.chns_enable:
            if (i == 0):
                return i
        return -1

    @classmethod
    def find_use_chn_index(cls):
        """Return an active media channel index.
        """
        for i in cls.chns_enable:
            if (i == 1):
                return i
        return -1

    def __init__(self,type):
        """Initialize the object.
        Args:
            type: Codec or container type.
        """
        self.chn = -1
        self.type = type

    def create(self):
        """Create the required media resources.
        """
        chn_index = Decoder.get_free_chn_index()
        if (chn_index == -1):
            raise OSError("Decoder has no free chn")
        else:
            Decoder.chns_enable[chn_index] = 1

        self.chn = chn_index
        Decoder.vb_create_pool(self.chn)

        ret = kd_mpi_vdec_attach_vb_pool(self.chn,Decoder.output_pool_id[self.chn])
        if (ret != 0):
            raise OSError("kd_mpi_vdec_attach_vb_pool failed,channel:",self.chn)

        attr = k_vdec_chn_attr()
        attr.pic_width = MAX_WIDTH
        attr.pic_height = MAX_HEIGHT
        attr.type = self.type
        attr.stream_buf_size = Decoder.input_buf_size

        ret = kd_mpi_vdec_create_chn(self.chn, attr)
        if (ret != 0):
            raise OSError("kd_mpi_vdec_create_chn failed,channel:",self.chn)

    def start(self):
        """Start processing.
        """
        ret = kd_mpi_vdec_start_chn(self.chn)
        if (ret != 0):
            raise OSError("kd_mpi_vdec_start_chn failed,channel:",self.chn)

    def stop(self, wait_eos=True):
        """Stop processing.
        Args:
            wait_eos: Whether to send an EOS packet and wait briefly for decoder drain.
        """
        if wait_eos:
            stream = k_vdec_stream()
            stream.end_of_stream = True
            stream.pts = 0
            stream.len = 0

            poolid = Decoder.input_pool_id[self.chn]
            blk_size = Decoder.input_buf_size
            handle = 0xffffffff
            for _ in range(20):
                handle = kd_mpi_vb_get_block(poolid, blk_size, "")
                if handle != 0xffffffff:
                    break
                time.sleep(0.02)

            if handle != 0xffffffff:
                try:
                    phys_addr = kd_mpi_vb_handle_to_phyaddr(handle)
                    stream.phy_addr = phys_addr
                    ret = kd_mpi_vdec_send_stream(self.chn, stream, 200)
                finally:
                    kd_mpi_vb_release_block(handle)
                if ret == 0:
                    status = k_vdec_chn_status()
                    os.exitpoint(os.EXITPOINT_ENABLE_SLEEP)
                    try:
                        for _ in range(50):
                            kd_mpi_vdec_query_status(self.chn, status)
                            if status.end_of_stream:
                                break
                            time.sleep(0.01)
                    finally:
                        os.exitpoint(os.EXITPOINT_ENABLE)

        ret = kd_mpi_vdec_stop_chn(self.chn)
        if (ret != 0):
            raise OSError("kd_mpi_vdec_stop_chn failed,channel:",self.chn)

    def decode(self, stream_data, pts=0, timeout_ms=-1, cancel_cb=None):
        """Decode input data.
        Args:
            stream_data: Encoded video data to decode.
            pts: Presentation timestamp in milliseconds.
            timeout_ms: Maximum wait time in milliseconds (-1 for unbounded).
            cancel_cb: Optional zero-arg callable returning True to abort waiting.
        Returns:
            True if the stream packet was submitted, False if cancelled or timed out.
        """
        blk_size = Decoder.input_buf_size
        stream_len = len(stream_data)
        if stream_len > blk_size:
            raise ValueError("stream_data length %d exceeds input buffer size %d" % (stream_len, blk_size))

        if cancel_cb is not None and cancel_cb():
            return False

        stream = k_vdec_stream()
        stream.end_of_stream = False
        stream.pts = pts

        poolid = Decoder.input_pool_id[self.chn]
        deadline = time.ticks_add(time.ticks_ms(), timeout_ms) if timeout_ms >= 0 else None

        while True:
            if cancel_cb is not None and cancel_cb():
                return False
            handle = kd_mpi_vb_get_block(poolid, blk_size, "")
            if handle != 0xffffffff:
                break
            if deadline is not None:
                rem = time.ticks_diff(deadline, time.ticks_ms())
                if rem <= 0:
                    return False
                time.sleep_ms(30 if rem > 30 else rem)
            else:
                time.sleep_ms(30)

        try:
            phys_addr = kd_mpi_vb_handle_to_phyaddr(handle)
            vir_data = kd_mpi_sys_mmap(phys_addr, blk_size)
            if not vir_data:
                raise OSError("kd_mpi_sys_mmap failed")
            try:
                if stream_len > 0:
                    uctypes.bytearray_at(vir_data, stream_len)[:] = stream_data
            finally:
                kd_mpi_sys_munmap(vir_data, blk_size)

            stream.len = stream_len
            stream.phy_addr = phys_addr

            if cancel_cb is None and timeout_ms < 0:
                ret = kd_mpi_vdec_send_stream(self.chn, stream, -1)
                if ret != 0:
                    raise OSError("kd_mpi_vdec_send_stream failed,channel:", self.chn)
                return True

            while True:
                if cancel_cb is not None and cancel_cb():
                    return False
                if deadline is not None:
                    rem = time.ticks_diff(deadline, time.ticks_ms())
                    if rem <= 0:
                        return False
                    step_ms = 100 if rem > 100 else rem
                else:
                    step_ms = 100
                ret = kd_mpi_vdec_send_stream(self.chn, stream, step_ms)
                if ret == 0:
                    return True
                err_u32 = ret & 0xffffffff
                if err_u32 == _K_ERR_VDEC_BUSY or err_u32 == _K_ERR_VDEC_BUF_FULL:
                    if cancel_cb is not None and cancel_cb():
                        return False
                    if deadline is not None and time.ticks_diff(deadline, time.ticks_ms()) <= 0:
                        return False
                    if err_u32 == _K_ERR_VDEC_BUF_FULL:
                        time.sleep_ms(10)
                    continue
                raise OSError("kd_mpi_vdec_send_stream failed,channel:", self.chn)
        finally:
            kd_mpi_vb_release_block(handle)

    def drain_output(self, expected_frames=0, timeout_ms=200, cancel_cb=None):
        """Wait briefly for decoded preroll frames to finish and release any unbound output."""
        frame_info = k_video_frame_info()
        supp_info = k_vdec_supplement_info()
        status = k_vdec_chn_status()
        deadline = time.ticks_add(time.ticks_ms(), timeout_ms) if timeout_ms > 0 else time.ticks_ms()
        while True:
            while kd_mpi_vdec_get_frame(self.chn, frame_info, supp_info, 0) == 0:
                kd_mpi_vdec_release_frame(self.chn, frame_info)
            if expected_frames <= 0:
                break
            if cancel_cb is not None and cancel_cb():
                break
            if kd_mpi_vdec_query_status(self.chn, status) == 0:
                if status.dec_stream_frames >= expected_frames:
                    break
            if time.ticks_diff(deadline, time.ticks_ms()) <= 0:
                break
            time.sleep_ms(5)
        while kd_mpi_vdec_get_frame(self.chn, frame_info, supp_info, 0) == 0:
            kd_mpi_vdec_release_frame(self.chn, frame_info)

    def reset(self):
        """Reset decoder channel state while preserving VB pools (for seeking)."""
        ret = kd_mpi_vdec_stop_chn(self.chn)
        if (ret != 0):
            raise OSError("kd_mpi_vdec_stop_chn failed,channel:", self.chn)
        ret = kd_mpi_vdec_destroy_chn(self.chn)
        if (ret != 0):
            raise OSError("kd_mpi_vdec_destroy_chn failed,channel:", self.chn)
        attr = k_vdec_chn_attr()
        attr.pic_width = MAX_WIDTH
        attr.pic_height = MAX_HEIGHT
        attr.type = self.type
        attr.stream_buf_size = Decoder.input_buf_size
        ret = kd_mpi_vdec_create_chn(self.chn, attr)
        if (ret != 0):
            raise OSError("kd_mpi_vdec_create_chn failed,channel:", self.chn)
        ret = kd_mpi_vdec_start_chn(self.chn)
        if (ret != 0):
            raise OSError("kd_mpi_vdec_start_chn failed,channel:", self.chn)

    def destroy(self):
        """Destroy and release media resources.
        """
        ret = kd_mpi_vdec_destroy_chn(self.chn)
        if (ret != 0):
            raise OSError("kd_mpi_vdec_destroy_chn failed,channel:",self.chn)

        ret = kd_mpi_vdec_detach_vb_pool(self.chn)
        if (ret != 0):
            raise OSError("kd_mpi_vdec_detach_vb_pool failed,channel:",self.chn)

        Decoder.chns_enable[self.chn] = 0
        Decoder.vb_destory_pool(self.chn)

    def get_vdec_channel(self):
        """Return the requested value.
        """
        return self.chn

    def bind_info(self, x = 0, y = 0, width = 1920,height = 1080,pix_format=PIXEL_FORMAT_YUV_SEMIPLANAR_420,chn = 0):
        """Return media channel binding information.
        Args:
            x: Horizontal coordinate in pixels.
            y: Vertical coordinate in pixels.
            width: Width in pixels.
            height: Height in pixels.
            pix_format: Pixel format.
            chn: Media channel number.
        """
        if (chn > VDEC_MAX_CHN_NUMS - 1):
            raise AssertionError(f"invaild chn id {chn}, should < {VDEC_MAX_CHN_NUMS - 1}")

        kwargs = {
            'src': (VIDEO_DECODE_MOD_ID, VDEC_DEV_ID, chn),
            'rect': (x, y, width, height),
            'pix_format': pix_format,
        }

        return kwargs
