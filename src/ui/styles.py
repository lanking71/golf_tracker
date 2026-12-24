"""
골프 테마 QSS(스타일시트) 모음.

색상: 배경 #1B4332(짙은 그린), 패널 #2D6A4F, 포인트 #D4A017(골드)
"""

QSS = """
/* 전체 창 배경 */
QMainWindow {
    background-color: #1B4332;
}

/* 카메라/궤적 결과를 보여줄 패널 라벨 */
QLabel#panel {
    background-color: #2D6A4F;
    color: white;
    border-radius: 8px;
    font-size: 16px;
    qproperty-alignment: AlignCenter;
}

/* 상단 상태 배지 라벨 */
QLabel#status {
    background-color: #D4A017;
    color: #1B4332;
    border-radius: 10px;
    padding: 8px 16px;
    font-size: 14px;
    font-weight: bold;
    qproperty-alignment: AlignCenter;
}

/* 28단계: 시뮬레이터 배지 - 진짜 모드와 헷갈리지 않게 골드가 아닌 눈에 띄는 주황빛 빨강 */
QLabel#sim_badge {
    background-color: #E85D04;
    color: white;
    border: 2px solid #FFBA08;
    border-radius: 10px;
    padding: 8px 16px;
    font-size: 15px;
    font-weight: bold;
    qproperty-alignment: AlignCenter;
}

/* 28단계: 시뮬레이터 조작판 버튼 (기본 버튼보다 여백을 조금 줄여 한 줄에 많이 들어가게) */
QPushButton#sim {
    padding: 10px 14px;
}

/* 경고 띠 (예: 해상도/왜곡 보정이 바뀌어 캘리브레이션을 다시 해야 할 때) */
QLabel#warning {
    background-color: #2D6A4F;
    color: #FFD166;
    border: 2px solid #D4A017;
    border-radius: 10px;
    padding: 8px 16px;
    font-size: 14px;
    font-weight: bold;
}

/* 캘리브레이션 안내 띠 (몇 번째 모서리를 찍을지, 거절 이유 등) */
QLabel#guide {
    background-color: #D4A017;
    color: #1B4332;
    border-radius: 10px;
    padding: 8px 16px;
    font-size: 14px;
    font-weight: bold;
}

/* 캘리브레이션 돋보기 (카메라 화면 위에 겹쳐 뜨는 확대 창) */
QLabel#magnifier {
    border: 2px solid #D4A017;
    border-radius: 4px;
    background-color: black;
}

/* 작은 안내 글 (마커 캘리브레이션은 게임에서 시작 등) */
QLabel#hint {
    background-color: #1F4A38;
    color: white;
    border-radius: 8px;
    padding: 8px 10px;
    font-size: 13px;
}

/* 설정창의 구역 제목 (예: 렌즈 왜곡 보정) */
QLabel#section {
    font-size: 15px;
    font-weight: bold;
    padding-top: 12px;
}

/* 기본 버튼 스타일 (초록 배경 + 흰 글씨) */
QPushButton {
    background-color: #2D6A4F;
    color: white;
    border: none;
    border-radius: 8px;
    padding: 14px 20px;
    font-size: 14px;
}
QPushButton:hover {
    background-color: #3B8564;
}
QPushButton:pressed {
    background-color: #24523D;
}

/* 캘리브레이션 버튼만 골드 강조 */
QPushButton#primary {
    background-color: #D4A017;
    color: #1B4332;
    font-weight: bold;
}
QPushButton#primary:hover {
    background-color: #E6B32A;
}
QPushButton#primary:pressed {
    background-color: #B8890F;
}

/* 27단계: 카메라 창 위 보기 전환 버튼 ("카메라 보기" / "전체 보기").
   선택된 버튼만 골드, 나머지는 기본 초록 버튼 */
QPushButton#view_toggle {
    padding: 8px 20px;
}
QPushButton#view_toggle:checked {
    background-color: #D4A017;
    color: #1B4332;
    font-weight: bold;
}

/* 지금 상태에서 누를 수 없는 버튼 (Tracker.can()이 False일 때) */
QPushButton:disabled {
    background-color: #1F4A38;
    color: #7FA898;
}
QPushButton#primary:disabled {
    background-color: #7A5D14;
    color: #C9B183;
}

/* 상단 메뉴 바 ('설정 > 검출 설정...') */
QMenuBar {
    background-color: #1B4332;
    color: white;
}
QMenuBar::item {
    background-color: transparent;
    padding: 6px 12px;
}
QMenuBar::item:selected {
    background-color: #2D6A4F;
    border-radius: 4px;
}
QMenu {
    background-color: #2D6A4F;
    color: white;
    border: 1px solid #1B4332;
}
QMenu::item {
    padding: 6px 20px;
}
QMenu::item:selected {
    background-color: #D4A017;
    color: #1B4332;
}

/* HSV 튜닝 다이얼로그 */
QDialog {
    background-color: #1B4332;
}
QDialog QLabel {
    color: white;
}

/* 37단계: 설정창 스크롤 영역 (내용이 화면보다 길 때) */
QScrollArea#settings_scroll, QWidget#settings_content {
    background-color: #1B4332;
    border: none;
}
QScrollBar:vertical {
    background-color: #2D6A4F;
    width: 12px;
    margin: 0;
    border-radius: 6px;
}
QScrollBar::handle:vertical {
    background-color: #D4A017;
    min-height: 40px;
    border-radius: 6px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: none;
}
QComboBox {
    background-color: #2D6A4F;
    color: white;
    border: none;
    border-radius: 6px;
    padding: 6px 10px;
}
QSlider::groove:horizontal {
    height: 6px;
    background: #2D6A4F;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #D4A017;
    width: 16px;
    margin: -6px 0;
    border-radius: 8px;
}

/* 궤적 패널 오른쪽의 요약 통계 카드 */
QLabel#stats_card {
    background-color: #1F4A38;
    color: white;
    border: 2px solid #D4A017;
    border-radius: 8px;
    padding: 14px;
    font-size: 15px;
}

/* 프로필/매트 설정 다이얼로그 */
QListWidget {
    background-color: #2D6A4F;
    color: white;
    border: none;
    border-radius: 6px;
    padding: 4px;
}
QListWidget::item {
    padding: 8px 10px;
    border-radius: 4px;
}
QListWidget::item:selected {
    background-color: #D4A017;
    color: #1B4332;
}
QSpinBox {
    background-color: #2D6A4F;
    color: white;
    border: none;
    border-radius: 6px;
    padding: 6px 10px;
}
QCheckBox {
    color: white;
    spacing: 8px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 2px solid #7FA898;
    background-color: #2D6A4F;
}
QCheckBox::indicator:checked {
    border: 2px solid #D4A017;
    background-color: #D4A017;
}
"""
