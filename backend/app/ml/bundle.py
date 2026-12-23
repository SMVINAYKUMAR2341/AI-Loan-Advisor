"""Release pins cover both files used by the inference pipeline."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import joblib

PINS = {
    "loan_model.joblib": "87945153b6634d0dfdfcb970dd1d7974320306900008b26f131e74f498a26b32",
    "loan_encoders.joblib": "a750ced7c00c8028574512a094745349d5f731a8a0c12dc8fc741c7a46b4c112",
}
ARTIFACT_ID = "sha256:" + sha256("".join(PINS.values()).encode("ascii")).hexdigest()
FEATURE_SCHEMA = "loan-inr-v2"


class IntegrityError(ValueError):
    pass


def load_bundle(directory):
    # Verify all bytes before unpickling either file, without reopening paths.
    buffers = []
    for name, expected in PINS.items():
        data = (Path(directory) / name).read_bytes()
        if sha256(data).hexdigest() != expected:
            raise IntegrityError("Inference artifact digest mismatch")
        buffers.append(BytesIO(data))
    return tuple(joblib.load(buf) for buf in buffers)
