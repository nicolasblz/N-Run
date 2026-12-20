from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    bin_seconds: float = 5.0
    max_record_gap: float = 10.0
    min_segment_seconds: float = 15.0
    penalty_floor: float = 5.0
    penalty_noise_factor: float = 6.0
    merge_relative: float = 0.08
    effort_relative: float = 0.10
    effort_absolute: float = 0.30
    dimension_tolerance: float = 0.08
    program_relative_tolerance: float = 0.05
    effort_pause_seconds: float = 30.0


@dataclass(frozen=True)
class Sample:
    start: float
    end: float
    distance: float
    speed: float
    chain: int = 0

    @property
    def seconds(self):
        return self.end - self.start


@dataclass(frozen=True)
class Block:
    start: float
    end: float
    distance: float
    seconds: float
    speed: float
    chain: int
