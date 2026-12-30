"""Run by the separate Python that has Timestral, never imported by Nanuk Sync.

Numbers come in on standard input and go out on standard output. The model is
read from the directory given as argument; nothing is downloaded.
"""

import json
import sys


def main() -> None:
    import numpy as np
    from timestral import TimestralForecaster

    asked = json.load(sys.stdin)
    contexts = np.array([[np.nan if v is None else v for v in c] for c in asked["contexts"]], dtype=float)
    model = TimestralForecaster.from_pretrained(sys.argv[1], local_files_only=True)
    forecast = model.forecast(contexts, prediction_length=asked["length"])

    def values(level: float) -> list[list[float]]:
        return np.asarray(forecast.quantile(level)).reshape(contexts.shape[0], asked["length"]).tolist()

    json.dump([{"low": low, "high": high} for low, high in zip(values(0.1), values(0.9))], sys.stdout)


if __name__ == "__main__":
    main()
