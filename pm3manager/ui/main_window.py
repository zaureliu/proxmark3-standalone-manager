"""Janela principal. Operações longas ficam numa QThread."""

from __future__ import annotations

import html
import os
import sys
import threading

from PySide6.QtCore import QElapsedTimer, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from pm3manager import __version__
from pm3manager.compatibility.engine import (
    FILTERS,
    Verdict,
    device_notice,
    evaluate_all,
    passes_filter,
)
from pm3manager.compatibility.rules import load_checkout_rules, shallow_checkout
from pm3manager.errors import AppError
from pm3manager.hardware.detector import detect_devices
from pm3manager.hardware.profile import (
    IdConfidence,
    IdentifyInput,
    authorization_invalidated,
    context_key,
    identify,
    operation_block,
    read_make_assignments,
)
from pm3manager.hardware.session import (
    IdentificationCache,
    ProbeAction,
    ProbeRequest,
    choose_probe,
    probe_profile,
)
from pm3manager.logging_setup import environment_name, latest_log_file, setup_logging
from pm3manager.messages import Msg
from pm3manager.models import (
    COMPATIBILITY_LABEL,
    Compatibility,
    Confidence,
    Device,
    Module,
)
from pm3manager.modules.catalog import can_apply, filter_modules
from pm3manager.paths import resource_path
from pm3manager.platform import backend_for
from pm3manager.preferences import Preferences
from pm3manager.ui.diagnostics_panel import DiagnosticsPanel
from pm3manager.ui.guide_panel import GuidePanel
from pm3manager.ui.identify_worker import IdentifyWorker
from pm3manager.ui.presentation import present_result
from pm3manager.ui.theme import LOG_KIND_COLORS, STATUS_COLORS, STYLESHEET
from pm3manager.ui.updates_panel import UpdatesPanel
from pm3manager.ui.worker import ServiceWorker
from pm3manager.workflow.context import AppContext
from pm3manager.workflow.service import ManagerService, build_config, incompatible_flash

_SPLIT_FLOOR = 48
_MAIN_SPLIT_FLOOR = 80
_AUTHORIZE_TEXT = (
    "Desmarcada, Aplicar módulo só compila. Marcada, essa operação grava a fullimage "
    "real com pm3-flash-fullimage e não pede outra confirmação. A autorização não é "
    "salva: ela acaba ao terminar, falhar ou ser desmarcada, e também ao abrir o aplicativo. "
    "Recompilar e Verificar dispositivo não gravam."
)


class _CompactBrowser(QTextBrowser):
    """A descrição do módulo rola aqui e não empurra os botões."""

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - API do Qt
        return QSize(0, 48)

    def sizeHint(self) -> QSize:  # noqa: N802 - API do Qt
        return QSize(220, 72)


class _CompactScroll(QScrollArea):
    def minimumSizeHint(self) -> QSize:  # noqa: N802 - API do Qt
        return QSize(0, 48)

    def sizeHint(self) -> QSize:  # noqa: N802 - API do Qt
        return QSize(220, 72)


class _HeightBody(QWidget):
    """Repassa a altura exigida pelo texto quebrado ao QScrollArea."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setObjectName("heightBody")

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - API do Qt
        hint = super().minimumSizeHint()
        return QSize(0, hint.height())

    def hasHeightForWidth(self) -> bool:  # noqa: N802 - API do Qt
        layout = self.layout()
        return bool(layout is not None and layout.hasHeightForWidth())

    def heightForWidth(self, width: int) -> int:  # noqa: N802 - API do Qt
        layout = self.layout()
        if layout is None:
            return super().heightForWidth(width)
        return layout.heightForWidth(width)


def _parse_split_sizes(text: str, count: int, floor: int) -> list[int] | None:
    parts = [item.strip() for item in str(text or "").split(",") if item.strip()]
    if len(parts) != count:
        return None
    try:
        values = [int(item) for item in parts]
    except ValueError:
        return None
    if any(item < floor for item in values) or sum(values) <= 0:
        return None
    return values


def _scrollable(body: QWidget, *, compact: bool = False) -> QScrollArea:
    scroll = _CompactScroll() if compact else QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setWidget(body)
    scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    scroll.setMinimumWidth(0)
    scroll.setMinimumHeight(0)
    scroll.setStyleSheet(
        "QScrollArea { background: transparent; border: none; }"
        "QScrollArea > QWidget > QWidget { background: transparent; }"
    )
    viewport = scroll.viewport()
    viewport.setAutoFillBackground(False)

    def _fit_width(event, area=scroll, content=body) -> None:
        QScrollArea.resizeEvent(area, event)
        content.setMaximumWidth(max(0, area.viewport().width()))

    scroll.resizeEvent = _fit_width  # type: ignore[method-assign]
    return scroll


def _section(parent: QVBoxLayout, title: str) -> QVBoxLayout:
    block = QVBoxLayout()
    block.setSpacing(4)
    caption = QLabel(title)
    caption.setObjectName("section")
    block.addWidget(caption)
    parent.addLayout(block)
    return block


def _wrapping_check(checkbox: QCheckBox, text: str) -> QWidget:
    checkbox.setText("")
    checkbox.setAccessibleName(text)
    checkbox.setToolTip(text)
    row = _HeightBody()
    row.setObjectName("checkRow")
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    label = QLabel(text)
    label.setWordWrap(True)
    label.setObjectName("checkText")
    layout.addWidget(checkbox, 0, Qt.AlignmentFlag.AlignTop)
    layout.addWidget(label, 1)

    def _press(event, box=checkbox, caption=label) -> None:
        if box.isEnabled() and event.button() == Qt.MouseButton.LeftButton:
            box.toggle()
            return
        QLabel.mousePressEvent(caption, event)

    label.mousePressEvent = _press  # type: ignore[method-assign]
    return row


class _NoMinWidthLabel(QLabel):
    """Texto de uma linha que não aumenta a largura mínima do cartão."""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(text, parent)
        self.setWordWrap(False)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - API do Qt
        return QSize(0, max(self.fontMetrics().height() + 2, 16))

    def sizeHint(self) -> QSize:  # noqa: N802 - API do Qt
        return QSize(0, self.minimumSizeHint().height())


class _WrappingButtons(QWidget):
    """Distribui os botões em linhas sem reduzir a largura abaixo do texto."""

    def __init__(self, buttons: list[QPushButton], parent=None) -> None:
        super().__init__(parent)
        self._buttons = buttons
        self._gap = 6
        self._guard = False
        for button in buttons:
            button.setParent(self)
            button.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

    def hasHeightForWidth(self) -> bool:  # noqa: N802 - API do Qt
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802 - API do Qt
        return self._arrange(width, apply=False)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - API do Qt
        return QSize(0, self.heightForWidth(max(self.width(), 180)))

    def resizeEvent(self, event) -> None:  # noqa: N802 - API do Qt
        super().resizeEvent(event)
        self._arrange(self.width(), apply=True)

    def showEvent(self, event) -> None:  # noqa: N802 - API do Qt
        super().showEvent(event)
        self._arrange(max(self.width(), 1), apply=True)

    def _arrange(self, width: int, apply: bool) -> int:
        width = max(int(width), 1)
        gap = self._gap
        rows: list[list[tuple[QPushButton, int, int]]] = []
        current: list[tuple[QPushButton, int, int]] = []
        used = 0
        for button in self._buttons:
            hint = button.sizeHint()
            bw = max(button.minimumSizeHint().width(), hint.width(), 32)
            bh = max(button.minimumHeight(), hint.height(), 32)
            if current and used + gap + bw > width:
                rows.append(current)
                current = []
                used = 0
            current.append((button, bw, bh))
            used += (gap if used else 0) + bw
        if current:
            rows.append(current)
        y = 0
        for row in rows:
            row_h = max(item[2] for item in row)
            natural = sum(item[1] for item in row) + gap * (len(row) - 1)
            extra = max(0, width - natural)
            share = extra // len(row)
            x = 0
            for button, bw, _bh in row:
                span = min(width, bw + share)
                if apply:
                    button.setGeometry(x, y, span, row_h)
                x += span + gap
            y += row_h + (gap if row is not rows[-1] else 0)
        height = max(y, 32)
        if apply and not self._guard and self.minimumHeight() != height:
            self._guard = True
            self.setMinimumHeight(height)
            self.updateGeometry()
            self._guard = False
        return height


class MainWindow(QMainWindow):
    WINDOW_MIN_WIDTH = 760
    WINDOW_MIN_HEIGHT = 520
    NARROW_LAYOUT_WIDTH = 980
    def __init__(self, context: AppContext) -> None:
        super().__init__()
        self.context = context
        self.service = ManagerService(
            context.env,
            context.prefs,
            context.shell,
            context.cache,
            context.lock,
            detect=detect_devices,
        )
        self._devices: list[Device] = []
        self._busy = False
        self._diagnostic_busy = False
        self._consume_authorization = False
        self._worker: ServiceWorker | None = None
        self._elapsed = QElapsedTimer()
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._tick)
        self.setWindowTitle("Proxmark3 Standalone Manager")
        self.resize(1240, 820)
        self.setMinimumSize(self.WINDOW_MIN_WIDTH, self.WINDOW_MIN_HEIGHT)
        self._top_narrow: bool | None = None
        self._splits_ready = False
        self._module_columns_custom = False
        self._profile = None
        self._profile_signature = None
        self._assessments = {}
        self._rules = None
        self._rules_repo = ""
        self._bound_identity_key = ""
        self._pinned_module_id = context.prefs.last_module_id
        self._filter_touched = False
        self._setting_filter = False
        self._filter_default_for = ""
        self._refreshing_modules = False
        self._identify_worker: IdentifyWorker | None = None
        self._identify_cancel = threading.Event()
        self._identify_cache = IdentificationCache()
        self._last_notice = None
        self._probe_timer = QTimer(self)
        self._probe_timer.setSingleShot(True)
        self._probe_timer.setInterval(400)
        self._probe_timer.timeout.connect(self._start_probe)
        self._fitting_columns = False
        self._fitting_text = False
        self._clamping = False
        self._split_save = QTimer(self)
        self._split_save.setSingleShot(True)
        self._split_save.setInterval(400)
        self._split_save.timeout.connect(self._persist_splits)
        self._build()
        self._apply_recovery_note()
        self._refresh_modules()
        self._select_last_module()
        self._sync_hardware_controls()
        self._refresh_config_text()
        self._refresh_firmware_label()
        self.set_status("Detectando")
        self._poll = QTimer(self)
        self._poll.setInterval(1500)
        self._poll.timeout.connect(self._poll_devices)
        self._poll.start()
        QTimer.singleShot(0, self._poll_devices)

    def _build(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("Proxmark3 Standalone Manager")
        title.setObjectName("title")
        self.subtitle = QLabel(self._subtitle_text())
        self.subtitle.setObjectName("muted")
        title_box.addWidget(title)
        title_box.addWidget(self.subtitle)
        header.addLayout(title_box)
        header.addStretch(1)
        self.status_pill = QLabel("Detectando")
        self.status_pill.setObjectName("statusPill")
        header.addWidget(self.status_pill)
        root.addLayout(header)

        self._top_split = QSplitter(Qt.Orientation.Horizontal)
        self._top_split.setObjectName("topSplit")
        self._top_split.setChildrenCollapsible(False)
        self._top_split.setHandleWidth(8)
        for index, widget in enumerate((self._device_card(), self._module_card(), self._operation_card())):
            self._top_split.addWidget(widget)
            self._top_split.setCollapsible(index, False)
        self._top_split.setStretchFactor(0, 3)
        self._top_split.setStretchFactor(1, 4)
        self._top_split.setStretchFactor(2, 3)
        self._top_split.setMinimumHeight(0)

        self.updates_panel = UpdatesPanel(self.context, self)
        self.updates_panel.setMinimumWidth(0)

        progress = self._progress_card()
        self._main_split = QSplitter(Qt.Orientation.Vertical)
        self._main_split.setObjectName("mainSplit")
        self._main_split.setChildrenCollapsible(False)
        self._main_split.setHandleWidth(8)
        self._main_split.addWidget(self._top_split)
        self._main_split.addWidget(self.updates_panel)
        self._main_split.addWidget(progress)
        for index, stretch in enumerate((62, 16, 22)):
            self._main_split.setStretchFactor(index, stretch)
            self._main_split.setCollapsible(index, False)
        self._main_split.splitterMoved.connect(self._schedule_split_save)
        self._top_split.splitterMoved.connect(self._schedule_split_save)
        operations = QWidget()
        operations_layout = QVBoxLayout(operations)
        operations_layout.setContentsMargins(0, 8, 0, 0)
        operations_layout.addWidget(self._main_split)
        self._pages = QTabWidget()
        self._pages.setObjectName("sectionTabs")
        self._pages.setDocumentMode(True)
        self._pages.addTab(operations, "Operações")
        self.diagnostics_panel = DiagnosticsPanel(
            self.context,
            self._selected_device,
            self._selected_module,
            self._diagnostic_blocked,
            self._set_diagnostic_busy,
            self._on_diagnostic_report,
        )
        self.guide_panel = GuidePanel(self.context.modules)
        self._pages.addTab(self.diagnostics_panel, "Diagnóstico")
        self._pages.addTab(self.guide_panel, "Manual")
        root.addWidget(self._pages, 1)

    def _card(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        frame = QFrame()
        frame.setObjectName("card")
        frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        frame.setMinimumWidth(0)
        frame.setMinimumHeight(0)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(8)
        label = QLabel(title)
        label.setObjectName("title")
        label.setStyleSheet("font-size: 15px; background: transparent;")
        layout.addWidget(label)
        if title == "Dispositivo":
            self.device_identity = _NoMinWidthLabel("Dispositivo: não identificado")
            self.device_identity.setObjectName("deviceIdentity")
            self.device_identity.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.device_identity.setToolTip(
                "Família, modelo, firmware, plataforma e confiança da identificação."
            )
            layout.addWidget(self.device_identity)
        return frame, layout

    def _comfortable_height(self, widget: QWidget) -> int:
        return max(32, widget.fontMetrics().height() + 16)

    def _labeled_value(self, caption: str, key: str) -> QWidget:
        box = QWidget()
        box.setObjectName("checkRow")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        cap = QLabel(caption)
        cap.setObjectName("muted")
        value = QLabel("—")
        value.setWordWrap(True)
        value.setObjectName("value")
        value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        value.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        layout.addWidget(cap)
        layout.addWidget(value)
        self.device_labels[key] = value
        return box

    def _device_card(self) -> QFrame:
        frame, layout = self._card("Dispositivo")
        self.device_labels = {}
        body = _HeightBody()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 2, 0)
        body_layout.setSpacing(10)

        backend = self.service.backend
        ports = _section(body_layout, backend.port_label)
        self.device_combo = QComboBox()
        self.device_combo.currentIndexChanged.connect(self._device_changed)
        self.device_combo.setMinimumHeight(self._comfortable_height(self.device_combo))
        ports.addWidget(self.device_combo)
        ports.addWidget(self._labeled_value("Porta detectada", "port"))
        ports.addWidget(self._labeled_value("Confiança", "usb"))

        space = _section(body_layout, backend.label)
        self.proxspace_label = QLabel(str(self._environment_path()))
        self.proxspace_label.setWordWrap(True)
        self.proxspace_label.setObjectName("muted")
        self.proxspace_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        space.addWidget(self.proxspace_label)
        self.proxspace_button = QPushButton("Selecionar checkout Iceman" if self._native else "Selecionar ProxSpace")
        self.proxspace_button.clicked.connect(self._choose_proxspace)
        self.proxspace_button.setMinimumHeight(self._comfortable_height(self.proxspace_button))
        space.addWidget(self.proxspace_button)

        checkout = _section(body_layout, "Checkout Iceman")
        self.repo_combo = QComboBox()
        self.repo_combo.currentTextChanged.connect(self._repo_changed)
        self.repo_combo.setMinimumHeight(self._comfortable_height(self.repo_combo))
        checkout.addWidget(self.repo_combo)
        self._populate_repo_combo()
        checkout.itemAt(0).widget().setVisible(not self._native)
        self.repo_combo.setVisible(not self._native)

        hardware = _section(body_layout, "Hardware")
        hardware.addWidget(self._labeled_value("Hardware", "hardware"))
        hardware.addWidget(self._labeled_value("Firmware", "firmware"))

        platform = _section(body_layout, "Configuração da plataforma")
        self.spi_check = QCheckBox()
        self.spi_check.setChecked(self.context.prefs.spi_flash_confirmada)
        self.spi_check.toggled.connect(self._spi_toggled)
        self.size_check = QCheckBox()
        self.size_check.toggled.connect(self._size_toggled)
        platform.addWidget(_wrapping_check(
            self.spi_check,
            "Confirmo que esta placa tem memória flash SPI externa",
        ))
        platform.addWidget(_wrapping_check(
            self.size_check,
            "Forçar PLATFORM_SIZE=256 (somente MCU com 256 KB internos)",
        ))

        technical = _section(body_layout, "Informações técnicas")
        technical.addWidget(self._labeled_value("Compilação", "config"))
        hint = QLabel(
            "O make lê Makefile.platform na raiz do checkout. O arquivo em pm3/ não entra nessa compilação. "
            "PM3GENERIC com LED_ORDER=PM3EASY define o chip AT91SAM7S; isso não identifica o modelo como Easy. "
            "MCU de 512 KB não usa PLATFORM_SIZE=256. MCU de 256 KB torna esse tamanho obrigatório. "
            "FLASH só entra com a flash SPI confirmada. RDV4 pode ser diagnosticado, mas não recebe esta imagem."
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        technical.addWidget(hint)
        body_layout.addStretch(1)
        self._device_scroll = _scrollable(body)
        self._device_scroll.setObjectName("deviceScroll")
        layout.addWidget(self._device_scroll, 1)
        return frame

    def _module_card(self) -> QFrame:
        frame, layout = self._card("Módulos Standalone")
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Pesquisar módulo, protocolo ou identificador")
        self.search_box.textChanged.connect(self._refresh_modules)
        self.search_box.setMinimumHeight(self._comfortable_height(self.search_box))
        self.search_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.category_combo = QComboBox()
        self.category_combo.addItems(
            ["Todas", "Low Frequency (LF)", "High Frequency (HF)", "Multimodo", "Outros"]
        )
        self.category_combo.currentTextChanged.connect(self._refresh_modules)
        self.category_combo.setMinimumHeight(self._comfortable_height(self.category_combo))
        self.category_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.compatibility_filter = QComboBox()
        self.compatibility_filter.setObjectName("compatibilityFilter")
        self.compatibility_filter.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.compatibility_filter.setMinimumContentsLength(16)
        self.compatibility_filter.setMinimumWidth(0)
        self.compatibility_filter.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        for value, label in FILTERS:
            self.compatibility_filter.addItem(label, value)
        todos = self.compatibility_filter.findData("todos")
        if todos >= 0:
            self.compatibility_filter.setCurrentIndex(todos)
        self.compatibility_filter.currentIndexChanged.connect(self._compatibility_filter_changed)
        self.compatibility_filter.setMinimumHeight(self._comfortable_height(self.compatibility_filter))
        self.compatibility_filter.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.fit_notice = _NoMinWidthLabel("")
        self.fit_notice.setObjectName("fitNotice")
        self.fit_notice.setVisible(False)
        self.module_filter_note = _NoMinWidthLabel("")
        self.module_filter_note.setObjectName("moduleFilterNote")
        self.module_filter_note.setVisible(False)
        layout.addWidget(self.search_box)
        layout.addWidget(self.category_combo)
        layout.addWidget(self.compatibility_filter)
        layout.addWidget(self.fit_notice)
        layout.addWidget(self.module_filter_note)
        self.module_table = QTableWidget(0, 4)
        self.module_table.setHorizontalHeaderLabels(["Identificador", "Nome", "Compatibilidade", "Cache"])
        self.module_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.module_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.module_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.module_table.setAlternatingRowColors(True)
        self.module_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.module_table.setWordWrap(False)
        self.module_table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self.module_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.module_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.module_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.module_table.setMinimumWidth(0)
        self.module_table.verticalHeader().setVisible(False)
        self.module_table.verticalHeader().setDefaultSectionSize(30)
        header = self.module_table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(64)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        header.sectionResized.connect(self._module_column_resized)
        self.module_table.itemSelectionChanged.connect(self._module_changed)
        layout.addWidget(self.module_table, 1)
        self.manual_button = QPushButton("Ver manual do módulo")
        self.manual_button.setMinimumHeight(self._comfortable_height(self.manual_button))
        self.manual_button.clicked.connect(self._open_module_manual)
        self.diagnosis_button = QPushButton("Ver diagnóstico completo")
        self.diagnosis_button.setMinimumHeight(self._comfortable_height(self.diagnosis_button))
        self.diagnosis_button.clicked.connect(self._open_diagnosis)
        self._module_links = _WrappingButtons([self.manual_button, self.diagnosis_button])
        layout.addWidget(self._module_links)
        return frame

    def _operation_card(self) -> QFrame:
        frame, layout = self._card("Operações")
        self._operation_frame = frame
        self.details = _CompactBrowser()
        self.details.setObjectName("operationDetails")
        self.details.setOpenExternalLinks(False)
        self.details.setMinimumHeight(36)
        self.details.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        details_body = _HeightBody()
        details_layout = QVBoxLayout(details_body)
        details_layout.setContentsMargins(0, 0, 0, 0)
        details_layout.setSpacing(6)
        self._authorize_detail = QLabel(_AUTHORIZE_TEXT)
        self._authorize_detail.setObjectName("hint")
        self._authorize_detail.setWordWrap(True)
        details_layout.addWidget(self._authorize_detail)
        details_layout.addWidget(self.details, 1)
        self._operation_details_scroll = _scrollable(details_body, compact=True)
        self._operation_details_scroll.setObjectName("operationDetailsScroll")
        self._operation_details_scroll.setMinimumHeight(36)
        layout.addWidget(self._operation_details_scroll, 1)

        fixed = _HeightBody()
        fixed.setObjectName("operationFixed")
        fixed_layout = QVBoxLayout(fixed)
        fixed_layout.setContentsMargins(0, 4, 0, 0)
        fixed_layout.setSpacing(6)
        self.confirm_uncertain = QCheckBox()
        self.confirm_uncertain.toggled.connect(self._uncertain_toggled)
        fixed_layout.addWidget(_wrapping_check(
            self.confirm_uncertain,
            "Confirmo os requisitos deste módulo neste Proxmark3",
        ))
        self.authorize_check = QCheckBox()
        self.authorize_check.setChecked(False)
        self.context.prefs.flash_autorizado = False
        self.authorize_check.toggled.connect(self._authorize_toggled)
        fixed_layout.addWidget(_wrapping_check(
            self.authorize_check,
            "Autorizar gravação real da fullimage no próximo Aplicar módulo",
        ))
        self._authorize_hint = QLabel(
            "Desmarcada, Aplicar módulo só compila. Marcada, grava a fullimage real nesta "
            "operação e a autorização não é salva. Recompilar e Verificar dispositivo não gravam."
        )
        self._authorize_hint.setObjectName("hint")
        self._authorize_hint.setWordWrap(True)
        self._authorize_hint.setToolTip(_AUTHORIZE_TEXT)
        fixed_layout.addWidget(self._authorize_hint)
        self.apply_button = QPushButton("Aplicar módulo")
        self.apply_button.setObjectName("primary")
        self.rebuild_button = QPushButton("Recompilar")
        self.verify_button = QPushButton("Verificar dispositivo")
        self.client_button = QPushButton("Abrir cliente Proxmark3")
        self.logs_button = QPushButton("Visualizar logs")
        self.apply_button.clicked.connect(self._apply)
        self.rebuild_button.clicked.connect(self._rebuild)
        self.verify_button.clicked.connect(self._verify)
        self.client_button.clicked.connect(self._open_client)
        self.logs_button.clicked.connect(self._show_logs)
        buttons = (
            self.apply_button,
            self.rebuild_button,
            self.verify_button,
            self.client_button,
            self.logs_button,
        )
        for button in buttons:
            button.setMinimumHeight(self._comfortable_height(button))
        self._operation_buttons = _WrappingButtons(list(buttons))
        fixed_layout.addWidget(self._operation_buttons)
        self.block_reason = QLabel("")
        self.block_reason.setObjectName("hint")
        self.block_reason.setWordWrap(True)
        fixed_layout.addWidget(self.block_reason)
        fixed.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._operation_fixed = fixed
        layout.addWidget(fixed, 0)
        return frame

    def _progress_card(self) -> QFrame:
        frame, layout = self._card("Progresso")
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(4)
        top = QHBoxLayout()
        self.stage_label = QLabel("Etapa: aguardando")
        self.stage_label.setWordWrap(True)
        self.elapsed_label = QLabel("Tempo decorrido: 00:00")
        self.elapsed_label.setObjectName("muted")
        top.addWidget(self.stage_label, 1)
        top.addWidget(self.elapsed_label, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setFixedHeight(max(14, self.fontMetrics().height()))
        layout.addWidget(self.progress)
        self.summary_label = QLabel("Conecte o Proxmark3 e escolha um módulo.")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)
        self._progress_note = QLabel(
            "Durante a gravação a porta pode sumir enquanto o bootloader reinicia. "
            "Isso não é, sozinho, uma falha. Se for preciso apertar o botão do Proxmark3, "
            "o programa avisa: ele não aperta o botão por você."
        )
        self._progress_note.setObjectName("hint")
        self._progress_note.setWordWrap(True)
        self._progress_note.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout.addWidget(self._progress_note)
        self.log_legend = QLabel(
            "Estados: Informação, Aviso, Erro operacional, Falha crítica, "
            "Evento de teste, Validação parcial e Validação concluída."
        )
        self.log_legend.setObjectName("hint")
        self.log_legend.setWordWrap(True)
        self.log_legend.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout.addWidget(self.log_legend)
        self.log_view = QTextEdit()
        self.log_view.setObjectName("progressLog")
        self.log_view.setReadOnly(True)
        self.log_view.setAcceptRichText(True)
        self.log_view.document().setMaximumBlockCount(2000)
        self.log_view.setFont(QFont("Consolas", 10))
        self.log_view.setMinimumHeight(48)
        self.log_view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.log_view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.log_view.setPlaceholderText(
            "O estado de cada operação aparece identificado. O texto técnico da compilação e da gravação permanece neste painel."
        )
        layout.addWidget(self.log_view, 1)
        frame.setMinimumHeight(120)
        return frame

    def set_status(self, status: str) -> None:
        self.status_pill.setText(status)
        color = STATUS_COLORS.get(status, "#8b95a5")
        self.status_pill.setStyleSheet(
            f"background: {color}; color: #14181f; border-radius: 10px; padding: 4px 10px; font-weight: 700;"
        )

    def _apply_recovery_note(self) -> None:
        if self.context.recovery_note:
            self._append_log(self.context.recovery_note + "\n")
            self.summary_label.setText(self.context.recovery_note)

    def _poll_devices(self) -> None:
        devices = detect_devices()
        previous = self._selected_device()
        self._devices = devices
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        if not devices:
            self.device_combo.addItem("Nenhum Proxmark3 detectado", None)
        if self._native and len(devices) > 1:
            self.device_combo.addItem("Selecione o dispositivo serial", None)
        for device in devices:
            suffix = "" if device.confidence == Confidence.HIGH else " — identificação não confiável"
            self.device_combo.addItem(device.label + suffix, self._device_key(device))
        chosen = -1
        prefs = self.context.prefs
        wanted = prefs.linux_serial_port if self._native else prefs.selected_serial
        if not self._native and wanted and not wanted.startswith(("serial:", "port:")):
            wanted = f"serial:{wanted}"
        wanted = wanted or (self._device_key(previous) if previous else "")
        if wanted:
            for index in range(self.device_combo.count()):
                if self.device_combo.itemData(index) == wanted:
                    chosen = index
                    break
        if chosen < 0 and devices:
            chosen = 0
        if chosen >= 0:
            self.device_combo.setCurrentIndex(chosen)
        self.device_combo.blockSignals(False)
        self._show_device(self._selected_device(), announce=not self._busy)
        self._after_devices()
        if not self._busy and not self._diagnostic_busy:
            if not devices:
                self.set_status("Desconectado")
            elif self._selected_device() and self._selected_device().confidence == Confidence.HIGH:
                if self.status_pill.text() in {"Detectando", "Desconectado", "Erro"}:
                    self.set_status("Conectado")
            else:
                self.set_status("Conectado")

    def _selected_device(self) -> Device | None:
        key = self.device_combo.currentData() if hasattr(self, "device_combo") else None
        for device in self._devices:
            if self._device_key(device) == key:
                return device
        return None

    def _device_changed(self) -> None:
        device = self._selected_device()
        if self._native:
            self.context.prefs.linux_serial_port = device.port if device else ""
        elif device and device.serial_number:
            self.context.prefs.selected_serial = device.serial_number
        elif device:
            self.context.prefs.selected_serial = device.identity_key
        self.context.prefs.save()
        self._show_device(device, announce=True)
        self._after_devices()
        if hasattr(self, "diagnostics_panel"):
            self.diagnostics_panel.mark_context()

    def _show_device(self, device: Device | None, announce: bool) -> None:
        if device is None:
            self.device_labels["hardware"].setText("Proxmark3 não encontrado")
            self.device_labels["port"].setText("—")
            self.device_labels["usb"].setText("Desconectado")
            if announce and not self._busy:
                self.summary_label.setText("Selecione o dispositivo serial." if self._devices else Msg.NOT_FOUND)
            self._update_actions()
            return
        self.device_labels["hardware"].setText(_hardware_caption(device, self.context.prefs))
        self.device_labels["port"].setText(device.port)
        confidence = "Alta" if device.confidence == Confidence.HIGH else "Não confiável"
        self.device_labels["usb"].setText(f"{confidence}. {device.reason}")
        if announce and not self._busy and device.confidence == Confidence.HIGH:
            reason = self.service.backend.port_error(device.port)
            self.summary_label.setText(reason or Msg.detected(device.port))
        elif announce and not self._busy:
            self.summary_label.setText(Msg.MODEL_UNCONFIRMED)
        self._update_actions()

    def _refresh_config_text(self) -> None:
        module = self._selected_module()
        config = build_config(module.id if module else "LF_SAMYRUN", self.context.prefs)
        extras = " ".join(config.extras) if config.extras else "nenhum"
        size = f"PLATFORM_SIZE={config.platform_size}" if config.platform_size else "PLATFORM_SIZE não definido (o make usa 512)"
        standalone = module.id if module else "nenhum"
        repo_file = self.context.env.repo_root / "Makefile.platform"
        if repo_file.is_file():
            body = repo_file.read_text(encoding="utf-8", errors="replace")
            if "BEGIN Proxmark3 Standalone Manager" in body:
                internal = "presente na raiz do checkout e gerenciado por este aplicativo"
            else:
                internal = "presente na raiz do checkout, mas não foi gerado por este aplicativo"
        else:
            internal = "ausente na raiz do checkout; sem ele o make escolhe PM3RDV4"
        external = "não encontrado"
        if self.context.env.external_makefile_text:
            external = "existe em pm3/, fora do checkout; o make não lê esse arquivo"
        text = (
            f"PM3GENERIC, LED_ORDER=PM3EASY, extras: {extras}, {size}, "
            f"STANDALONE={standalone}. Repositório {self.context.env.repo_root.name} "
            f"({self.context.env.version}; identificador do arquivo de versão "
            f"{self.context.env.commit}, não é o Git HEAD). "
            f"Makefile.platform efetivo: {internal}. Arquivo externo: {external}."
        )
        self.device_labels["config"].setText(text)

    def _sync_hardware_controls(self) -> None:
        mcu = self.context.prefs.detected_mcu or ""
        small = "256" in mcu and "512" not in mcu
        large = "512" in mcu
        self.size_check.blockSignals(True)
        self.size_check.setEnabled(False)
        self.size_check.setChecked(small)
        self.size_check.blockSignals(False)
        wanted = True if small else False
        if (small or large or self.context.prefs.platform_size_256) and self.context.prefs.platform_size_256 != wanted:
            self.context.prefs.platform_size_256 = wanted
            self.context.prefs.save()
        self.spi_check.blockSignals(True)
        self.spi_check.setChecked(self.context.prefs.spi_flash_confirmada)
        self.spi_check.blockSignals(False)

    def _refresh_firmware_label(self) -> None:
        prefs = self.context.prefs
        if not any((prefs.detected_mcu, prefs.detected_external_flash, prefs.detected_standalone)):
            return
        self.device_labels["firmware"].setText(
            _firmware_text(
                {
                    "firmware": self.context.env.version,
                    "mcu": prefs.detected_mcu,
                    "flash_externa": prefs.detected_external_flash,
                    "flash_size": prefs.detected_flash_size,
                    "standalone": prefs.detected_standalone,
                }
            )
        )

    def _refresh_modules(self) -> None:
        current = self._selected_module()
        pinned = self._pinned_module_id or (current.id if current else "")
        modules = filter_modules(
            self.context.modules,
            self.search_box.text() if hasattr(self, "search_box") else "",
            self.category_combo.currentText() if hasattr(self, "category_combo") else "Todas",
        )
        selected_filter = self._selected_filter()
        visible = [
            module
            for module in modules
            if passes_filter(self._assessments.get(module.id), selected_filter)
        ]
        self._refreshing_modules = True
        self.module_table.setRowCount(len(visible))
        toolchain = self.service.toolchain
        for row, module in enumerate(visible):
            config = build_config(module.id, self.context.prefs)
            cache = self.context.cache.status(self.context.env, config, toolchain)
            assessment = self._assessments.get(module.id)
            compatibility = assessment.marker() if assessment is not None else COMPATIBILITY_LABEL[module.compatibility]
            values = (module.id, module.name, compatibility, cache)
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, module.id)
                    item.setToolTip(f"{module.id}\n{module.name}")
                elif column == 1:
                    item.setToolTip(f"{module.name}\n\n{module.description}")
                elif column == 2 and assessment is not None:
                    item.setToolTip(self._assessment_tip(assessment))
                self.module_table.setItem(row, column, item)
        self._fit_module_columns()
        if pinned and any(module.id == pinned for module in visible):
            self._select_module(pinned)
            self._set_filter_note("")
        else:
            self.module_table.clearSelection()
            if pinned and selected_filter not in {"", "todos"}:
                self._set_filter_note("O módulo selecionado não está neste filtro.")
            else:
                self._set_filter_note("")
        self._refreshing_modules = False
        self._module_changed()

    def _select_last_module(self) -> None:
        if self.context.prefs.last_module_id:
            self._select_module(self.context.prefs.last_module_id)

    def _select_module(self, module_id: str) -> None:
        for row in range(self.module_table.rowCount()):
            item = self.module_table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) == module_id:
                self.module_table.selectRow(row)
                return

    def _selected_module(self) -> Module | None:
        if not hasattr(self, "module_table"):
            return None
        row = self.module_table.currentRow()
        if row < 0:
            return None
        item = self.module_table.item(row, 0)
        if item is None:
            return None
        module_id = item.data(Qt.ItemDataRole.UserRole)
        for module in self.context.modules:
            if module.id == module_id:
                return module
        return None

    def _module_changed(self) -> None:
        if self._refreshing_modules:
            return
        module = self._selected_module()
        if module is not None:
            self._pinned_module_id = module.id
        self.confirm_uncertain.blockSignals(True)
        if module is None:
            self.details.setPlainText("Selecione um módulo.")
            row = self.confirm_uncertain.parentWidget()
            if row is not None:
                row.setVisible(False)
            self.confirm_uncertain.setVisible(False)
        else:
            self.context.prefs.last_module_id = module.id
            self.context.prefs.save()
            lines = [
                module.id,
                module.name,
                "",
                module.description,
                "",
                f"Frequência: {module.frequency}",
                f"Categoria: {module.category.value}",
                f"Compatibilidade: {COMPATIBILITY_LABEL[module.compatibility]}",
                *self._assessment_lines(module.id),
                f"Requisitos: {module.hardware_requirements}",
                f"Arquivo: {module.source_file or 'não mapeado'}",
                "",
                "Limitações:",
                *[f"• {item}" for item in module.limitations],
                "",
                "Teste o modo Standalone apenas com tags próprias de laboratório, "
                "depois de desconectar o cabo USB. O comportamento de rádio não é provado pela gravação.",
            ]
            self.details.setPlainText("\n".join(lines))
            uncertain = module.compatibility == Compatibility.UNCERTAIN
            row = self.confirm_uncertain.parentWidget()
            if row is not None:
                row.setVisible(uncertain)
            self.confirm_uncertain.setVisible(uncertain)
            self.confirm_uncertain.setChecked(module.id in self.context.prefs.confirmed_uncertain_modules)
        self.confirm_uncertain.blockSignals(False)
        self._refresh_config_text()
        self._update_actions()
        if hasattr(self, "diagnostics_panel"):
            self.diagnostics_panel.mark_context()

    def _update_actions(self) -> None:
        module = self._selected_module()
        device = self._selected_device()
        allowed, reason = can_apply(module, self.context.prefs) if module else (False, "Selecione um módulo.")
        pipeline = operation_block(self._active_profile(), self.context.prefs.detected_firmware_kind)
        hardware_block = pipeline
        if allowed and module is not None and self.context.prefs.flash_autorizado and not hardware_block:
            try:
                hardware_block = incompatible_flash(
                    self.context.prefs,
                    build_config(module.id, self.context.prefs),
                )
            except AppError:
                hardware_block = ""
        if hardware_block:
            notice = hardware_block
        elif not allowed:
            notice = reason
        elif self.context.prefs.flash_autorizado:
            notice = "A próxima operação Aplicar módulo gravará a fullimage real neste dispositivo."
        else:
            notice = "Gravação desligada. Aplicar módulo apenas compila."
        self.block_reason.setText(notice)
        occupied = self._busy or self._diagnostic_busy
        self.authorize_check.setEnabled(not occupied)
        self.apply_button.setEnabled((not occupied) and allowed and not hardware_block)
        self.rebuild_button.setEnabled((not occupied) and allowed and not pipeline)
        if hasattr(self, "proxspace_button"):
            self.proxspace_button.setEnabled(not occupied)
            self.repo_combo.setEnabled(not occupied)
        high = device is not None and device.confidence == Confidence.HIGH
        self.verify_button.setEnabled((not occupied) and high)
        self.client_button.setEnabled((not occupied) and high)
        self.logs_button.setEnabled(True)
        if hasattr(self, "manual_button"):
            self.manual_button.setEnabled(module is not None)

    def _subtitle_text(self) -> str:
        return f"Versão {__version__}  ·  firmware {self.context.env.version}"

    def _populate_repo_combo(self) -> None:
        self.repo_combo.blockSignals(True)
        self.repo_combo.clear()
        names = list(self.context.env.available_repos) or [self.context.env.repo_root.name]
        for name in names:
            self.repo_combo.addItem(name)
        index = self.repo_combo.findText(self.context.env.repo_root.name)
        if index >= 0:
            self.repo_combo.setCurrentIndex(index)
        self.repo_combo.blockSignals(False)
        self.proxspace_label.setText(str(self._environment_path()))
        if hasattr(self, "subtitle"):
            self.subtitle.setText(self._subtitle_text())

    @property
    def _native(self) -> bool:
        return self.context.env.platform_name == "linux"

    def _device_key(self, device: Device) -> str:
        return device.port if self._native else device.identity_key

    def _environment_path(self):
        return self.context.env.proxspace_root or self.context.env.repo_root

    def _choose_proxspace(self) -> None:
        if self._busy:
            return
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Selecionar o checkout Iceman" if self._native else "Selecionar a pasta do ProxSpace",
            str(self._environment_path()),
        )
        if not chosen:
            return
        prefs = self.context.prefs
        field = self.service.backend.path_field
        previous = getattr(prefs, field)
        setattr(prefs, field, chosen)
        if not self._native:
            prefs.repo_dirname = ""
        prefs.save()
        if not self._reload_context() and self._native:
            setattr(prefs, field, previous)
            prefs.save()

    def _repo_changed(self, name: str) -> None:
        if self._busy or not name or name == self.context.env.repo_root.name:
            return
        self.context.prefs.repo_dirname = name
        self.context.prefs.save()
        self._reload_context()

    def _diagnostic_blocked(self) -> bool:
        if self._busy:
            return True
        lock = self.context.lock
        return bool(lock.locked and lock.owner != "diagnostics")

    def _set_diagnostic_busy(self, running: bool) -> None:
        self._diagnostic_busy = running
        if running:
            self.set_status("Diagnosticando")
        self._update_actions()

    def _open_module_manual(self) -> None:
        module = self._selected_module()
        if module is None or not hasattr(self, "guide_panel"):
            return
        self.guide_panel.show_module(module.id)
        self._pages.setCurrentWidget(self.guide_panel)

    def _reload_context(self) -> bool:
        if self._busy or self._diagnostic_busy:
            return False
        try:
            fresh = AppContext.load()
        except AppError as exc:
            QMessageBox.critical(
                self,
                "Proxmark3 Standalone Manager",
                f"{exc.message}\n\nCódigo: {exc.code}\n\n{exc.technical}",
            )
            return False
        self.context = fresh
        self._consume_authorization = False
        self.authorize_check.blockSignals(True)
        self.authorize_check.setChecked(False)
        self.authorize_check.blockSignals(False)
        self.service = ManagerService(
            fresh.env,
            fresh.prefs,
            fresh.shell,
            fresh.cache,
            fresh.lock,
            detect=detect_devices,
        )
        self._populate_repo_combo()
        self._refresh_modules()
        self._select_last_module()
        self._sync_hardware_controls()
        self._refresh_config_text()
        self._refresh_firmware_label()
        self.summary_label.setText(f"{self.service.backend.label} em uso: {self._environment_path()}")
        if hasattr(self, "updates_panel"):
            self.updates_panel.rebind(fresh)
        if hasattr(self, "diagnostics_panel"):
            self.diagnostics_panel.rebind(fresh)
        if hasattr(self, "guide_panel"):
            self.guide_panel.set_modules(fresh.modules)
        self._rules = None
        self._rules_repo = ""
        self._identify_cache.invalidate()
        self._after_devices()
        return True


    def _spi_toggled(self, checked: bool) -> None:
        self.context.prefs.spi_flash_confirmada = checked
        self.context.prefs.spi_flash_recusada = not checked
        self.context.prefs.save()
        self._recompute()
        self._refresh_config_text()

    def _size_toggled(self, checked: bool) -> None:
        mcu = self.context.prefs.detected_mcu or ""
        small = "256" in mcu and "512" not in mcu
        if checked and not small:
            self.size_check.blockSignals(True)
            self.size_check.setChecked(False)
            self.size_check.blockSignals(False)
            return
        self.context.prefs.platform_size_256 = checked
        self.context.prefs.save()
        self._refresh_config_text()

    def _uncertain_toggled(self, checked: bool) -> None:
        module = self._selected_module()
        if module is None:
            return
        confirmed = set(self.context.prefs.confirmed_uncertain_modules)
        if checked:
            confirmed.add(module.id)
        else:
            confirmed.discard(module.id)
        self.context.prefs.confirmed_uncertain_modules = sorted(confirmed)
        self.context.prefs.save()
        self._update_actions()

    def _authorize_toggled(self, checked: bool) -> None:
        if checked:
            answer = QMessageBox.question(
                self,
                "Autorizar gravação",
                "A gravação real envia somente a fullimage ao Proxmark3 conectado.\n"
                "O bootloader não será alterado e nenhuma recuperação forçada será feita.\n\n"
                "Esta autorização vale somente para a próxima operação Aplicar módulo.\n"
                "Essa operação grava o firmware real e não pede nova confirmação.\n"
                "Ao terminar, falhar ou ser desmarcada, a autorização é desligada.\n"
                "Ela não fica salva e não volta na próxima abertura do aplicativo.",
            )
            if answer != QMessageBox.StandardButton.Yes:
                self._revoke_flash_authorization(update_summary=True)
                return
        self.context.prefs.flash_autorizado = checked
        self.context.prefs.save()
        if checked:
            self.summary_label.setText(
                "Gravação real autorizada só para o próximo Aplicar módulo. Essa operação grava a fullimage."
            )
        else:
            self.summary_label.setText("Gravação real desativada. Aplicar módulo apenas compila.")
        self._update_actions()

    def _revoke_flash_authorization(self, *, update_summary: bool) -> None:
        self.context.prefs.flash_autorizado = False
        self._consume_authorization = False
        self.context.prefs.save()
        self.authorize_check.blockSignals(True)
        self.authorize_check.setChecked(False)
        self.authorize_check.blockSignals(False)
        if update_summary:
            self.summary_label.setText("Gravação real desativada. Aplicar módulo apenas compila.")
            self._update_actions()

    def _apply(self) -> None:
        module = self._selected_module()
        if module is None:
            return
        authorized = bool(self.context.prefs.flash_autorizado)
        chosen = module
        device = self._selected_device()
        self._start(
            lambda on_log, on_stage, chosen=chosen, device=device, authorized=authorized: self.service.apply(
                chosen,
                device,
                force_rebuild=False,
                flash_authorized=authorized,
                on_stage=on_stage,
                on_log=on_log,
                profile=self._active_profile(),
            ),
            consumes_authorization=authorized,
        )

    def _rebuild(self) -> None:
        module = self._selected_module()
        if module is None:
            return
        self._start(
            lambda on_log, on_stage: self.service.recompile(
                module,
                on_stage=on_stage,
                on_log=on_log,
                profile=self._active_profile(),
            ),
            consumes_authorization=False,
        )

    def _verify(self) -> None:
        self._start(
            lambda on_log, on_stage: self.service.verify(self._selected_device(), on_stage=on_stage, on_log=on_log),
            consumes_authorization=False,
        )

    def _open_client(self) -> None:
        if self.context.lock.locked:
            self._show_result_message(Msg.BUSY, "E010", "warning")
            return
        device = self._selected_device()
        if device is None or device.confidence != Confidence.HIGH:
            self.summary_label.setText(Msg.NOT_FOUND if device is None else Msg.MODEL_UNCONFIRMED)
            return
        try:
            self.service.backend.launch(self.context.env, device.port, self.context.shell.work_dir)
        except AppError as exc:
            self._append_log(f"{exc.message}\n{exc.technical}\n")
            self.summary_label.setText(exc.message)
            self.set_status("Erro")
            return
        self.summary_label.setText(f"Cliente aberto em {device.port}.")
        self._append_log(f"Cliente Proxmark3 solicitado em {device.port}.\n")

    def _show_logs(self) -> None:
        path = latest_log_file()
        dialog = QDialog(self)
        dialog.setWindowTitle("Logs")
        dialog.resize(760, 480)
        layout = QVBoxLayout(dialog)
        caption = QLabel(
            "Log operacional. Eventos de teste ficam em diretório separado e não entram neste arquivo."
        )
        caption.setWordWrap(True)
        caption.setObjectName("hint")
        layout.addWidget(caption)
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setFont(QFont("Consolas", 10))
        if path.is_file():
            data = path.read_text(encoding="utf-8", errors="replace")
            view.setPlainText(data[-100_000:])
        else:
            view.setPlainText("Ainda não há log em disco.")
        layout.addWidget(view)
        button = QPushButton("Abrir pasta de logs")
        def _open_folder() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

        button.clicked.connect(_open_folder)
        layout.addWidget(button)
        dialog.exec()

    def _start(self, action, *, consumes_authorization: bool = False) -> None:
        if self._busy:
            self.summary_label.setText(Msg.BUSY)
            return
        self._consume_authorization = consumes_authorization
        self._busy = True
        self._update_actions()
        self.progress.setRange(0, 0)
        self._elapsed.start()
        self._clock.start()
        self._append_log("\n--- nova operação ---\n")
        self._worker = ServiceWorker(action)
        self._worker.log_ready.connect(self._append_log)
        self._worker.stage_changed.connect(self._on_stage)
        self._worker.completed.connect(self._finished)
        self._worker.start()

    def _on_stage(self, stage: str, status: str) -> None:
        self.stage_label.setText(f"Etapa: {stage}")
        if status in STATUS_COLORS:
            self.set_status(status)
        self._append_log(f"[{stage}]\n")

    def _finished(self, result) -> None:
        self._busy = False
        if self._consume_authorization:
            self._revoke_flash_authorization(update_summary=False)
        self._clock.stop()
        self.progress.setRange(0, 1)
        view = present_result(result, environment=environment_name())
        self.progress.setValue(0 if view.pending or not result.ok else 1)
        self.summary_label.setText(f"{result.message}  ({result.code})")
        self.stage_label.setText(f"Etapa: {result.stage or result.message}")
        self._append_log(f"{result.code}: {result.message}", kind=view.kind, label=view.label)
        if result.technical:
            self._append_log("Detalhe técnico:\n" + result.technical[-2000:])
        if result.details.get("firmware") or result.details.get("mcu"):
            self._sync_hardware_controls()
            self._refresh_firmware_label()
            self.device_labels["firmware"].setText(_firmware_text(result.details))
            device = self._selected_device()
            if device is not None:
                self.device_labels["hardware"].setText(_hardware_caption(device, self.context.prefs))
        if view.status:
            self.set_status(view.status)
        elif result.ok:
            self.set_status("Pronto" if self._selected_device() else "Desconectado")
        else:
            self.set_status("Erro")
        self._refresh_modules()
        self._update_actions()
        self._show_result_message(result.message, result.code, view.dialog)

    def _show_result_message(self, message: str, code: str, dialog: str = "information") -> None:
        boxes = {
            "warning": QMessageBox.warning,
            "critical": QMessageBox.critical,
            "information": QMessageBox.information,
        }
        boxes.get(dialog, QMessageBox.information)(
            self,
            "Proxmark3 Standalone Manager",
            f"{message}\n\nCódigo: {code}",
        )

    def _tick(self) -> None:
        seconds = self._elapsed.elapsed() // 1000
        self.elapsed_label.setText(f"Tempo decorrido: {seconds // 60:02d}:{seconds % 60:02d}")

    def _append_log(self, text: str, *, kind: str = "", label: str = "") -> None:
        if not text:
            return
        color = LOG_KIND_COLORS.get(kind, "#d7dde6")
        safe = html.escape(text.rstrip("\n")).replace("\n", "<br>")
        prefix = ""
        if label:
            prefix = f"<span style='color:{color};font-weight:700'>[{html.escape(label)}]</span> "
        self.log_view.append(
            f"<span style='color:#d7dde6;font-family:Consolas,monospace'>{prefix}{safe}</span>"
        )

    def showEvent(self, event) -> None:  # noqa: N802 - API do Qt
        super().showEvent(event)
        if self._splits_ready:
            self._fit_module_columns()
            return
        self._top_narrow = None
        self._apply_top_orientation()
        self._apply_saved_main_sizes()
        self._fit_module_columns()
        self._fit_wrapped_text(self._device_scroll)
        self._fit_wrapped_text(self._operation_fixed)
        self._fit_wrapped_text(self._progress_note.parentWidget())
        self._clamp_main_split()
        self._splits_ready = True

    def resizeEvent(self, event) -> None:  # noqa: N802 - API do Qt
        super().resizeEvent(event)
        if not self.isVisible() or not hasattr(self, "_top_split"):
            return
        self._apply_top_orientation()
        self._fit_module_columns()
        if self._fitting_text or not hasattr(self, "_device_scroll"):
            return
        self._fitting_text = True
        try:
            self._fit_wrapped_text(self._device_scroll)
            self._fit_wrapped_text(self._operation_fixed)
            self._sync_operation_floor()
            self._clamp_main_split()
        finally:
            self._fitting_text = False

    def _fit_wrapped_text(self, root: QWidget | QScrollArea) -> None:
        body = root.widget() if isinstance(root, QScrollArea) else root
        if body is None:
            return
        for label in body.findChildren(QLabel):
            if not label.wordWrap() or label.width() < 20:
                continue
            needed = label.heightForWidth(label.width())
            line = max(label.fontMetrics().height(), 16)
            if needed < line:
                needed = line
            if abs(label.minimumHeight() - needed) > 1:
                label.setMinimumHeight(needed)
        body.updateGeometry()

    def _operation_floor(self) -> int:
        width = self._operation_fixed.width()
        if width < 80:
            width = max(180, self._operation_frame.width() - 28)
        fixed = self._operation_fixed.heightForWidth(max(width, 180))
        details = self._operation_details_scroll.minimumHeight()
        return fixed + details + 14 + 14 + 28 + 8

    def _sync_operation_floor(self) -> None:
        floor = self._operation_floor()
        if abs(self._operation_frame.minimumHeight() - floor) > 4:
            self._operation_frame.setMinimumHeight(floor)
        top_floor = floor if not self._top_narrow else max(floor, 160)
        if abs(self._top_split.minimumHeight() - top_floor) > 4:
            self._top_split.setMinimumHeight(top_floor)

    def _apply_top_orientation(self) -> None:
        central = self.centralWidget()
        width = central.width() if central is not None else self.width()
        narrow = width < self.NARROW_LAYOUT_WIDTH
        changed = narrow != self._top_narrow
        self._top_narrow = narrow
        target = Qt.Orientation.Vertical if narrow else Qt.Orientation.Horizontal
        if self._top_split.orientation() != target:
            self._top_split.setOrientation(target)
            changed = True
        self._sync_operation_floor()
        if changed:
            self._apply_saved_top_sizes()

    def _apply_saved_main_sizes(self) -> None:
        sizes = _parse_split_sizes(self.context.prefs.ui_main_split, 3, _MAIN_SPLIT_FLOOR)
        if sizes is None:
            total = max(self._main_split.height(), 480)
            updates = min(self.updates_panel.maximumHeight(), max(96, total * 16 // 100))
            progress = max(110, total * 22 // 100)
            top = max(0, total - updates - progress)
            sizes = [top, updates, progress]
        self._main_split.setSizes(sizes)
        self._clamp_main_split()

    def _clamp_main_split(self) -> None:
        if self._clamping or not hasattr(self, "_main_split"):
            return
        sizes = self._main_split.sizes()
        if len(sizes) != 3 or sum(sizes) <= 0:
            return
        total = sum(sizes)
        top, updates, progress = sizes
        updates_cap = max(72, self.updates_panel.maximumHeight())
        updates_floor = min(updates_cap, max(72, min(self.updates_panel.minimumHeight(), 140)))
        progress_floor = min(100, max(72, total // 6))
        top_floor = min(self._operation_floor(), max(160, total - updates_floor - progress_floor))
        if updates > updates_cap:
            top += updates - updates_cap
            updates = updates_cap
        if progress < progress_floor and top > top_floor:
            move = min(top - top_floor, progress_floor - progress)
            top -= move
            progress += move
        if top < top_floor:
            need = top_floor - top
            take = min(need, max(0, progress - progress_floor))
            progress -= take
            need -= take
            take = min(need, max(0, updates - updates_floor))
            updates -= take
            need -= take
            top = total - updates - progress
        new = [top, updates, progress]
        if new == sizes:
            return
        self._clamping = True
        try:
            self._main_split.setSizes(new)
        finally:
            self._clamping = False

    def _apply_saved_top_sizes(self) -> None:
        raw = self.context.prefs.ui_top_split_narrow if self._top_narrow else self.context.prefs.ui_top_split
        sizes = _parse_split_sizes(raw, 3, _SPLIT_FLOOR)
        if sizes is None:
            total = self._top_split.height() if self._top_narrow else self._top_split.width()
            total = max(total, 300)
            if self._top_narrow:
                sizes = [total // 3, total // 3, total - (2 * (total // 3))]
            else:
                sizes = [total * 3 // 10, total * 4 // 10, total - (total * 7 // 10)]
        self._top_split.setSizes(sizes)

    def _schedule_split_save(self, *_args) -> None:
        if not self._splits_ready:
            return
        self._split_save.start()

    def _persist_splits(self) -> None:
        if not self._splits_ready:
            return
        main = self._main_split.sizes()
        top = self._top_split.sizes()
        if len(main) != 3 or len(top) != 3:
            return
        if any(item < _MAIN_SPLIT_FLOOR for item in main) or any(item < _SPLIT_FLOOR for item in top):
            return
        prefs = self.context.prefs
        main_text = ",".join(str(item) for item in main)
        top_text = ",".join(str(item) for item in top)
        if self._top_narrow:
            unchanged = prefs.ui_main_split == main_text and prefs.ui_top_split_narrow == top_text
            prefs.ui_top_split_narrow = top_text
        else:
            unchanged = prefs.ui_main_split == main_text and prefs.ui_top_split == top_text
            prefs.ui_top_split = top_text
        if unchanged:
            return
        prefs.ui_main_split = main_text
        prefs.save()

    def _fit_module_columns(self) -> None:
        if self._module_columns_custom or not hasattr(self, "module_table"):
            return
        header = self.module_table.horizontalHeader()
        width = self.module_table.viewport().width()
        if width < 80:
            return
        plan = {0: 0.22, 2: 0.20, 3: 0.14}
        self._fitting_columns = True
        header.blockSignals(True)
        for index, fraction in plan.items():
            header.resizeSection(index, max(header.minimumSectionSize(), int(width * fraction)))
        header.blockSignals(False)
        self._fitting_columns = False

    def _module_column_resized(self, *_args) -> None:
        if self._fitting_columns or not self._splits_ready:
            return
        self._module_columns_custom = True

    def _selected_filter(self) -> str:
        if not hasattr(self, "compatibility_filter"):
            return "todos"
        return str(self.compatibility_filter.currentData() or "todos")

    def _set_filter_note(self, text: str) -> None:
        if not hasattr(self, "module_filter_note"):
            return
        self.module_filter_note.setText(text)
        self.module_filter_note.setToolTip(text)
        self.module_filter_note.setVisible(bool(text))

    def _assessment_tip(self, assessment) -> str:
        lines = [
            assessment.summary,
            f"Hardware: {assessment.hardware.value}",
            f"Firmware/checkout: {assessment.firmware.value}",
            f"Suporte deste aplicativo: {assessment.operational.value}",
        ]
        lines.extend(assessment.reasons[:6])
        lines.extend(assessment.conflicts[:4])
        return "\n".join(lines)

    def _assessment_lines(self, module_id: str) -> list[str]:
        assessment = self._assessments.get(module_id)
        if assessment is None:
            return []
        lines = [
            assessment.summary,
            f"Hardware: {assessment.hardware.value}",
            f"Firmware/checkout: {assessment.firmware.value}",
            f"Suporte deste aplicativo: {assessment.operational.value}",
        ]
        if assessment.reasons:
            lines.append("Evidências:")
            lines.extend(f"• {item}" for item in assessment.reasons[:8])
        if assessment.conflicts:
            lines.append("Conflitos:")
            lines.extend(f"• {item}" for item in assessment.conflicts[:4])
        return lines

    def _compatibility_filter_changed(self) -> None:
        if self._setting_filter:
            return
        self._filter_touched = True
        self._refresh_modules()

    def _open_diagnosis(self) -> None:
        if hasattr(self, "diagnostics_panel"):
            self._pages.setCurrentWidget(self.diagnostics_panel)

    def _active_profile(self):
        profile = self._profile
        device = self._selected_device() if hasattr(self, "device_combo") else None
        if profile is None or profile.stale or device is None:
            return None
        if profile.identity_key != device.identity_key:
            return None
        return profile

    def _after_devices(self) -> None:
        if not hasattr(self, "device_identity"):
            return
        device = self._selected_device()
        key = self._device_key(device) if device is not None else ""
        if authorization_invalidated(self._bound_identity_key, key):
            self._revoke_flash_authorization(update_summary=False)
            self._identify_cache.invalidate()
            if self._profile is not None:
                self._profile.stale = True
            self._filter_touched = False
            self._filter_default_for = ""
            self._identify_cancel.set()
            self._identify_cancel = threading.Event()
        self._bound_identity_key = key
        self._schedule_identification()

    def _schedule_identification(self) -> None:
        device = self._selected_device()
        request = ProbeRequest(
            has_device=device is not None,
            locked=bool(self.context.lock.locked or self._busy or self._diagnostic_busy),
            port_free=True,
            cache_fresh=False,
            under_test="PYTEST_CURRENT_TEST" in os.environ,
        )
        action = choose_probe(request)
        if action in {ProbeAction.NONE, ProbeAction.SKIP_TEST, ProbeAction.DEFER}:
            self._publish_observed(deferred=action == ProbeAction.DEFER)
            return
        cached = None
        if device is not None:
            cached = self._identify_cache.lookup(device.identity_key, self.context.env.commit)
        if cached is not None:
            self._show_identification(cached)
            return
        if self._identify_worker is not None and self._identify_worker.isRunning():
            return
        self._probe_timer.start()

    def _publish_observed(self, *, deferred: bool) -> None:
        profile = identify(self._observed_input(source="usb"))
        if deferred:
            profile.active_deferred = True
            profile.evidence = profile.evidence + (
                "Identificação ativa adiada enquanto a porta está em uso.",
            )
        self._show_identification(profile)

    def _start_probe(self) -> None:
        device = self._selected_device()
        if device is None or self._busy or self._diagnostic_busy:
            self._publish_observed(deferred=self._busy or self._diagnostic_busy)
            return
        if self.context.lock.locked:
            self._publish_observed(deferred=True)
            return
        if self._identify_worker is not None and self._identify_worker.isRunning():
            return
        free, _reason = self.service.port_free(device.port)
        if not free:
            self._publish_observed(deferred=True)
            return
        cancel = self._identify_cancel
        expected = device.identity_key
        platform, led = self._configured_assignment()

        def job():
            return probe_profile(
                env=self.context.env,
                device=device,
                lock=self.context.lock,
                port_free=self.service.port_free,
                cancel=cancel,
                device_count=len(self._devices),
                configured_platform=platform,
                led_order=led,
                prefs_kind=self.context.prefs.detected_firmware_kind,
                work_dir=self.context.shell.work_dir,
            )

        worker = IdentifyWorker(job)
        worker.finished_profile.connect(lambda profile, expected=expected: self._on_profile(profile, expected))
        self._identify_worker = worker
        worker.start()

    def _on_profile(self, profile, expected: str) -> None:
        self._identify_worker = None
        device = self._selected_device()
        if profile is None or device is None or device.identity_key != expected:
            return
        if profile.identity_key != device.identity_key:
            return
        self._identify_cache.store(device.identity_key, self.context.env.commit, profile)
        self._show_identification(profile)

    def _on_diagnostic_report(self, report) -> None:
        device = self._selected_device()
        technical = getattr(report, "technical", "") or ""
        if device is None or not technical.strip():
            return
        stamp = context_key(device)
        reported = str(getattr(report, "context_key", ""))
        if stamp and not reported.startswith(stamp + "|"):
            return
        platform, led = self._configured_assignment()
        profile = identify(
            IdentifyInput(
                device=device,
                device_count=len(self._devices),
                client_text=technical,
                client_exit=0,
                expected_version=self.context.env.version,
                configured_platform=platform,
                led_order=led,
                prefs_kind=self.context.prefs.detected_firmware_kind,
                source="diagnostico",
            )
        )
        if profile.identity_key != device.identity_key:
            return
        self._identify_cache.store(device.identity_key, self.context.env.commit, profile)
        self._show_identification(profile)

    def _show_identification(self, profile) -> None:
        signature = (
            profile.identity_key,
            profile.confidence.value,
            profile.model.value,
            profile.family.value,
            profile.reported_firmware,
            profile.spi.value,
            profile.reading_ok,
            profile.stale,
            profile.block_pipeline,
            profile.active_deferred,
            profile.source,
        )
        changed = signature != self._profile_signature
        self._profile = profile
        self._profile_signature = signature
        self._update_identity_label()
        if changed:
            self._recompute()
        else:
            self._set_notice(device_notice(profile, self._current_assessment()))
            self._update_actions()
        self._maybe_default_filter(profile)

    def _maybe_default_filter(self, profile) -> None:
        if self._filter_touched or not profile.reading_ok:
            return
        if "PYTEST_CURRENT_TEST" in os.environ:
            return
        if profile.confidence not in {
            IdConfidence.CONFIRMADA,
            IdConfidence.PROVAVEL,
            IdConfidence.FAMILIA_CONHECIDA,
        }:
            return
        if profile.source not in {"cliente", "diagnostico"}:
            return
        if self._filter_default_for == profile.identity_key:
            return
        if not any(item.overall == Verdict.COMPATIBLE for item in self._assessments.values()):
            return
        index = self.compatibility_filter.findData("compativeis")
        if index < 0:
            return
        self._setting_filter = True
        self.compatibility_filter.setCurrentIndex(index)
        self._setting_filter = False
        self._filter_default_for = profile.identity_key
        self._refresh_modules()

    def _recompute(self) -> None:
        rules = self._ensure_rules()
        self._assessments = evaluate_all(
            self.context.modules,
            self._profile,
            rules,
            spi_checkbox=bool(self.context.prefs.spi_flash_confirmada),
        )
        if hasattr(self, "module_table"):
            self._refresh_modules()
        self._set_notice(device_notice(self._profile, self._current_assessment()))
        if hasattr(self, "apply_button"):
            self._update_actions()

    def _current_assessment(self):
        module = self._selected_module() if hasattr(self, "module_table") else None
        if module is None:
            return None
        return self._assessments.get(module.id)

    def _observed_input(self, source: str) -> IdentifyInput:
        device = self._selected_device() if hasattr(self, "device_combo") else None
        platform, led = self._configured_assignment()
        return IdentifyInput(
            device=device,
            device_count=len(self._devices),
            expected_version=self.context.env.version,
            configured_platform=platform,
            led_order=led,
            prefs_kind=self.context.prefs.detected_firmware_kind,
            source=source,
        )

    def _configured_assignment(self) -> tuple[str, str]:
        path = self.context.env.repo_root / "Makefile.platform"
        try:
            text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
        except OSError:
            text = ""
        platform, led, _notes = read_make_assignments(text)
        return platform, led

    def _ensure_rules(self):
        repo = str(self.context.env.repo_root)
        if self._rules is not None and self._rules_repo == repo:
            return self._rules
        manual = ""
        try:
            from pm3manager.guide.catalog import load_reviewed

            manual = load_reviewed().checkout_commit
        except Exception:
            manual = ""
        self._rules = load_checkout_rules(
            self.context.env.repo_root,
            manual_commit=manual,
            observed_commit="",
            shallow=shallow_checkout(self.context.env.repo_root),
        )
        self._rules_repo = repo
        return self._rules

    def _update_identity_label(self) -> None:
        if not hasattr(self, "device_identity"):
            return
        profile = self._profile
        if profile is None:
            self.device_identity.setText("Dispositivo: não identificado")
            self.device_identity.setToolTip("")
            return
        self.device_identity.setText(profile.compact_label())
        detail = [
            f"Confiança: {profile.confidence.value}",
            f"Família: {profile.family.value}",
            f"Modelo: {profile.model.value}",
            f"Firmware reportado: {profile.reported_firmware or 'não informado'}",
            f"Plataforma configurada: {profile.configured_platform or 'não lida'}",
            f"Suporte operacional: {profile.operational.value}",
        ]
        detail.extend(profile.evidence[:8])
        self.device_identity.setToolTip("\n".join(detail))

    def _set_notice(self, text: str) -> None:
        if not hasattr(self, "fit_notice") or text == self._last_notice:
            return
        self._last_notice = text
        self.fit_notice.setText(text)
        self.fit_notice.setToolTip(text)
        self.fit_notice.setVisible(bool(text))

    def _stop_identification(self) -> None:
        self._probe_timer.stop()
        self._identify_cancel.set()
        worker = self._identify_worker
        if worker is not None and worker.isRunning():
            worker.wait(4000)
        self._identify_worker = None

    def closeEvent(self, event) -> None:  # noqa: N802 - API do Qt
        if self._busy:
            QMessageBox.warning(
                self,
                "Operação em andamento",
                "Espere a compilação ou a gravação terminar antes de fechar.",
            )
            event.ignore()
            return
        if self._diagnostic_busy and hasattr(self, "diagnostics_panel"):
            self.diagnostics_panel.shutdown()
            self._diagnostic_busy = False
        self._stop_identification()
        self._split_save.stop()
        self._persist_splits()
        if hasattr(self, "updates_panel"):
            self.updates_panel.shutdown()
        event.accept()


def _hardware_caption(device: Device, prefs: Preferences) -> str:
    mcu = prefs.detected_mcu or ""
    flash = prefs.detected_external_flash or ""
    size = prefs.detected_flash_size or ""
    if "512" in mcu:
        flash_text = ""
        if flash:
            flash_text = f", flash SPI {flash}" + (f" {size}" if size else "")
        return (
            f"Proxmark3 — {mcu}{flash_text}. "
            "Modelo comercial não confirmado; não tratar como Easy de 256 KB nem como RDV4."
        )
    if "easy" in device.hardware_name.lower():
        return "Proxmark3 — o driver USB lista um perfil Easy. O MCU ainda não confirmou o modelo."
    return device.hardware_name


def _firmware_text(details: dict) -> str:
    parts = [str(details.get("firmware", "") or "")]
    mcu = str(details.get("mcu", "") or "")
    if mcu:
        parts.append(mcu)
    flash = str(details.get("flash_externa", "") or "")
    size = str(details.get("flash_size", "") or "")
    if flash:
        parts.append("flash SPI " + flash + (f" ({size})" if size else ""))
    if details.get("standalone"):
        banner = str(details["standalone"])
        if details.get("etapa_modulo") == "nao_confirmado" or details.get("validacao") == "parcial":
            parts.append(f"modo informado, não confirmado: {banner}")
        else:
            parts.append(banner)
    if "512" in mcu:
        parts.append("compilação PM3GENERIC sem PLATFORM_SIZE=256")
    return "; ".join(part for part in parts if part)


def _load_context_with_prompt() -> AppContext | None:
    while True:
        try:
            return AppContext.load()
        except AppError as exc:
            if exc.code not in {"E001", "E002"} or (
                exc.code == "E002" and not backend_for().native
            ):
                QMessageBox.critical(
                    None,
                    "Proxmark3 Standalone Manager",
                    f"{exc.message}\n\nCódigo: {exc.code}\n\n{exc.technical}",
                )
                return None
            backend = backend_for()
            label = "checkout Iceman" if backend.path_field == "linux_checkout" else "ProxSpace"
            answer = QMessageBox.question(
                None,
                f"{label} indisponível",
                f"{exc.message}\n\n{exc.technical}\n\nDeseja selecionar a pasta de {label}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return None
            chosen = QFileDialog.getExistingDirectory(None, f"Selecionar a pasta de {label}")
            if not chosen:
                return None
            prefs = Preferences.load()
            setattr(prefs, backend.path_field, chosen)
            prefs.save()


def run_gui() -> int:
    setup_logging()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)
    app.setApplicationName("Proxmark3 Standalone Manager")
    icon = resource_path("assets", "icon.ico")
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    context = _load_context_with_prompt()
    if context is None:
        return 1
    window = MainWindow(context)
    if icon.is_file():
        window.setWindowIcon(QIcon(str(icon)))
    window.show()
    return app.exec()
