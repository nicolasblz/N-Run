"""Separate elevation gains and losses on continuous, time-weighted tracks."""

from .tables import number


class ElevationProfile:
    def __init__(self, track, smoothing_s):
        self.track = track
        self.ascent = [0.0]
        self.descent = [0.0]
        self.coverage = [0.0]
        previous = track.points[0].get("altitude_m")
        previous = previous if number(previous) else None
        for index, point in enumerate(track.points, 1):
            end = track.times[index]
            start = max(track.times[0], end - smoothing_s)
            covered = track.area(track.coverage["altitude_m"], start, end)
            altitude = (
                track.area(track.integrals["altitude_m"], start, end) / covered
                if number(point.get("altitude_m"))
                and covered >= end - start - 1e-9
                and covered > 0
                else None
            )
            valid = previous is not None and altitude is not None
            delta = altitude - previous if valid else 0.0
            self.ascent.append(self.ascent[-1] + max(0.0, delta))
            self.descent.append(self.descent[-1] + max(0.0, -delta))
            self.coverage.append(
                self.coverage[-1] + (end - track.times[index - 1] if valid else 0.0)
            )
            previous = altitude

    def totals(self, start, end):
        if self.track.area(self.coverage, start, end) < end - start - 1e-9:
            return None, None
        return (
            self.track.area(self.ascent, start, end),
            self.track.area(self.descent, start, end),
        )
