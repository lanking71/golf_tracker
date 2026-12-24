"""
매트 위에 가만히 놓인 다른 공들의 자리를 여러 장의 사진으로 기억한다.

예전에는 사진 1장으로 찾은 결과로 기억 전체를 바꿨다. 그 한 장에서 공을 놓치면(그림자·사람·경계값에 걸린 크기 등)
기억이 통째로 사라졌고, 추적 중에 그 공이 '퍼팅한 공'으로 잡혔다 (현장 로그 2026-12-19~24).

규칙
  - CONFIRM_SEEN번 보이면 기억한다 (한 장짜리 잡티는 기억하지 않는다).
  - 기억한 자리가 FORGET_MISSES번 '연속으로' 비어 있을 때만 지운다. 한 번이라도 다시 보이면 처음부터 센다.
  - 방금 '정지'로 끝난 공의 자리는 바로 기억한다 (remember).

이 모듈은 위치 목록만 다룬다. 사진에서 공을 찾는 일은 src/engine.py가 한다. 좌표는 모두 처리 프레임의 px다.
"""

import math
from dataclasses import dataclass

CONFIRM_SEEN = 2  # 이만큼 보이면 '놓인 공'으로 기억한다
FORGET_MISSES = 5  # 이만큼 연속으로 안 보이면 지운다 (0.5초마다 보므로 약 2.5초)


@dataclass
class ParkedSpot:
    """공이 놓인 자리 하나."""

    pos: tuple[float, float]
    seen: int = 1  # 보인 횟수
    missed: int = 0  # 마지막으로 보인 뒤 연속으로 안 보인 횟수

    @property
    def confirmed(self) -> bool:
        return self.seen >= CONFIRM_SEEN


def _distance(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


class ParkedBallMemory:
    """놓인 공 자리 목록."""

    def __init__(self):
        self.spots: list[ParkedSpot] = []

    def positions(self) -> list[tuple[float, float]]:
        """확실히 놓여 있다고 보는 자리들."""
        return [spot.pos for spot in self.spots if spot.confirmed]

    def unconfirmed(self) -> list[ParkedSpot]:
        """한 번만 보여서 아직 확인이 필요한 자리들."""
        return [spot for spot in self.spots if not spot.confirmed]

    def clear(self) -> None:
        self.spots = []

    def nearest(self, pos, radius: float) -> ParkedSpot | None:
        """pos에서 radius(px) 안에 있는 가장 가까운 자리."""
        near = [spot for spot in self.spots if _distance(spot.pos, pos) <= radius]
        return min(near, key=lambda spot: _distance(spot.pos, pos), default=None)

    def remember(self, pos, radius: float) -> None:
        """확인을 기다리지 않고 바로 기억한다 (방금 멈춘 공 등). 이미 있는 자리면 새 위치로 고친다."""
        spot = self.nearest(pos, radius)
        if spot is None:
            spot = ParkedSpot(pos)
            self.spots.append(spot)
        spot.pos, spot.seen, spot.missed = (float(pos[0]), float(pos[1])), max(spot.seen, CONFIRM_SEEN), 0

    def drop(self, pos) -> None:
        """그 자리를 지운다 (공이 맞아서 떠났거나, 이미 치운 것을 확인했을 때)."""
        self.spots = [spot for spot in self.spots if spot.pos != pos]

    def drop_near(self, pos, radius: float) -> None:
        self.spots = [spot for spot in self.spots if _distance(spot.pos, pos) >= radius]

    def update(self, found, radius_at) -> list[ParkedSpot]:
        """매트를 한 번 다 본 결과로 기억을 고친다.

        found: 이번에 찾은 공 위치들. radius_at(pos): 같은 자리로 볼 거리(px)
        반환: 기억한 자리 중 이번에 '처음으로' 안 보인 것들 (로그용)
        """
        rest = [(float(x), float(y)) for x, y in found]
        newly_missed, kept = [], []
        for spot in self.spots:
            near = min(rest, key=lambda p: _distance(p, spot.pos), default=None)
            if near is not None and _distance(near, spot.pos) <= radius_at(spot.pos):
                rest.remove(near)
                spot.pos, spot.seen, spot.missed = near, spot.seen + 1, 0
                kept.append(spot)
                continue
            if not spot.confirmed:
                continue  # 한 번만 보이고 사라짐 = 잡티나 지나가던 것
            spot.missed += 1
            if spot.missed == 1:
                newly_missed.append(spot)
            if spot.missed < FORGET_MISSES:
                kept.append(spot)
        self.spots = kept + [ParkedSpot(pos) for pos in rest]
        return newly_missed
