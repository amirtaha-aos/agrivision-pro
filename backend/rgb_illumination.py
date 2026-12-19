"""Conservative RGB exposure normalization for crop scouting."""
import cv2
import numpy as np

RGB_METHOD = 'chromatic_exposure_v2'


def exposure_gain(frame):
    """One bounded achromatic gain, estimated from robust brightness percentiles."""
    stride = max(1, max(frame.shape[:2]) // 360)
    values = frame[::stride, ::stride].max(axis=2)
    level, highlight = np.percentile(values, (80, 98))
    if level < 40 or level >= 125:
        return 1.0
    return max(1.0, min(1.85, 125.0 / level, 239.0 / highlight))


def exposure_corrected(frame, gain):
    if gain == 1.0:
        return frame
    lookup = np.minimum(np.rint(np.arange(256) * gain), 255).astype(np.uint8)
    return cv2.LUT(frame, lookup)


def minimum_supported_value(gain):
    return max(18, np.ceil(30 / gain))


def capture_quality(frame, gain=None):
    """Measure capture quality at the same scale for reports and live inspection."""
    scale = min(1., 1280 / max(frame.shape[:2]))
    if scale < 1:
        frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    # BGR uint8 input. Avoid full-frame float64 arrays and two slow reductions
    # across interleaved channels. A 3x3 cross Laplacian fits exactly in int16.
    blue, green, red = cv2.split(frame)
    value = cv2.max(cv2.max(blue, green), red)
    if gain is None:
        gain = exposure_gain(frame)
    low_light = value < minimum_supported_value(gain)
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    _, deviation = cv2.meanStdDev(cv2.Laplacian(gray, cv2.CV_16S))
    raw_sharpness = float(deviation[0, 0]) ** 2
    sharpness = raw_sharpness * gain * gain
    clipped = cv2.countNonZero(cv2.inRange(frame, (246, 246, 246), (255, 255, 255))) / value.size
    channel_clipped = np.count_nonzero(value >= 250) / value.size
    issues = []
    if sharpness < 35 or raw_sharpness < 14:
        issues.append('blur_or_low_texture')
    if np.count_nonzero(low_light) / value.size > .40:
        issues.append('underexposed')
    if clipped > .25 or channel_clipped > .35:
        issues.append('clipped_highlights')
    return dict(sharpness=round(sharpness, 2), dark_fraction=round(np.count_nonzero(value < 30) / value.size, 4),
                clipped_fraction=round(clipped, 4), channel_clipped_fraction=round(channel_clipped, 4),
                light_support_pct=round(np.count_nonzero(~low_light & (value <= 245)) / value.size * 100, 2),
                exposure_gain=round(gain, 3), issues=issues, thresholds_validated=False)


def colour_evidence(frame, gain, *, green_sat=35, green_max=95,
                    yellow_sat=35, yellow_hue=(15, 34), yellow_value=30):
    """Hue and excess green use the original colour. Unsupported pixels are excluded."""
    hue, saturation, value = cv2.split(cv2.cvtColor(frame, cv2.COLOR_BGR2HSV))
    # The absolute floor keeps quantization/noise in deep shadows out of the masks.
    valid_light = (value >= minimum_supported_value(gain)) & (value <= 245)
    blue, green_channel, red = cv2.split(frame.astype(np.float32))
    total = np.maximum(blue + green_channel + red, 1.0)
    excess_green = (2 * green_channel - red - blue) / total
    green = (valid_light & (saturation >= green_sat) & (hue >= 35) & (hue <= green_max)
             & (excess_green >= .035))
    yellow = (valid_light & (saturation >= yellow_sat) & (hue >= yellow_hue[0])
              & (hue <= yellow_hue[1]) & (value >= np.ceil(yellow_value / gain)))
    return green, yellow, valid_light, saturation, excess_green
