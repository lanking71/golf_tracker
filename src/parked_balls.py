"""
매트 위에 가만히 놓인 다른 공들의 자리를 여러 장의 사진으로 기억한다.

예전에는 사진 1장으로 찾은 결과로 기억 전체를 바꿨다. 그 한 장에서 공을 놓치면(그림자·사람·경계값에 걸린 크기 등)
기억이 통째로 사라졌고, 추적 중에 그 공이 '퍼팅한 공'으로 잡혔다 (현장 로그 2026-12-19~24).

규칙
  - CONFIRM_SEEN번 보이면 기억한다 (한 장짜리 잡티는 기억하지 않는다).
  - 기억한 자리가 FORGET_MISSES번 '연속으로' 비어 있을 때만 지운다. 한 번이라도 다시 보이면 처음부터 센다.
  - 방금 '정지'로 끝난 공의 자리는 바로 기억한다 (remember).
  - 공 색 덩어리는 있는데 크기·모양이 공과 다르면 '모름'이다 (비춘 그림의 빛이 겹친 공 등). 빈자리로 세지 않는다.
  - 공 하나는 한 번만 기억한다. MERGE_RADII보다 가까운 자리는 하나로 합친다 (검출 색이 여럿이면 같은 공이 두 번 나온다).

이 모듈은 위치 목록만 다룬다. 사진에서 공을 찾는 일은 src/engine.py가 한다. 좌표는 모두 처리 프레임의 px다.
"""

import math
from dataclasses import dataclass

CONFIRM_SEEN = 2  # 이만큼 보이면 '놓인 공'으로 기억한다
FORGET_MISSES = 5  # 이만큼 연속으로 안 보이면 지운다 (0.5초마다 보므로 약 2.5초)
# 공 반지름의 이 배수(= 공 지름의 0.75배)보다 가까운 두 자리는 같은 공이다. 진짜 공 두 개는 지름보다 가까울 수 없고,
# 맞닿은 두 공은 좌표가 몇 px 흔들려도 이보다 멀다
MERGE_RADII = 1.5


@dataclass
class ParkedSpot:
    """공이 놓인 자리 하나."""

    pos: tuple[float, float]
    seen: int = 1  # 보인 횟수
    missed: int = 0  # 마지막으로 보인 뒤 연속으로 안 보인 횟수
    unsure: bool = False  # 마지막으로 봤을 때 '모름'이었는지 (공 색 덩어리는 있으나 공으로 볼 수 없음)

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
        spot.unsure = False
        self.merge(lambda _pos: radius, first=spot)

    def merge(self, radius_at, first: ParkedSpot | None = None) -> None:
        """너무 가까운 자리들을 하나로 합친다. 더 여러 번 보인 자리를 남긴다 (first가 있으면 그 자리를 먼저 남긴다)."""
        kept: list[ParkedSpot] = []
        for spot in sorted(self.spots, key=lambda s: (s is not first, -s.seen)):
            if all(_distance(spot.pos, other.pos) >= radius_at(other.pos) * MERGE_RADII for other in kept):
                kept.append(spot)
        self.spots = [spot for spot in self.spots if any(spot is k for k in kept)]  # 원래 순서대로

    def drop(self, pos) -> None:
        """그 자리를 지운다 (공이 맞아서 떠났거나, 이미 치운 것을 확인했을 때)."""
        self.spots = [spot for spot in self.spots if spot.pos != pos]

    def drop_near(self, pos, radius: float) -> None:
        self.spots = [spot for spot in self.spots if _distance(spot.pos, pos) >= radius]

    def update(self, found, radius_at, is_unsure=None) -> list[ParkedSpot]:
        """매트를 한 번 다 본 결과로 기억을 고친다.

        found: 이번에 찾은 공 위치들. radius_at(pos): 같은 자리로 볼 거리(px)
        is_unsure(pos): 공으로 못 찾은 자리에 공 색 덩어리가 있는지 (있으면 치운 것으로 세지 않는다)
        반환: 기억한 자리 중 이번에 '처음으로' 안 보인 것들 (로그용)
        """
        rest = [(float(x), float(y)) for x, y in found]
        newly_missed, kept = [], []
        for spot in self.spots:
            near = min(rest, key=lambda p: _distance(p, spot.pos), default=None)
            if near is not None and _distance(near, spot.pos) <= radius_at(spot.pos):
                rest.remove(near)
                spot.pos, spot.seen, spot.missed, spot.unsure = near, spot.seen + 1, 0, False
                kept.append(spot)
                continue
            if not spot.confirmed:
                continue  # 한 번만 보이고 사라짐 = 잡티나 지나가던 것
            was_unsure, spot.unsure = spot.unsure, is_unsure is not None and is_unsure(spot.pos)
            if spot.unsure:
                if not was_unsure:
                    newly_missed.append(spot)
                kept.append(spot)
                continue
            spot.missed += 1
            if spot.missed == 1:
                newly_missed.append(spot)
            if spot.missed < FORGET_MISSES:
                kept.append(spot)
        self.spots = kept + [ParkedSpot(pos) for pos in rest]
        self.merge(radius_at)
        return newly_missed
