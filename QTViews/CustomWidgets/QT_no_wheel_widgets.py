"""
Varianti "wheel-safe" dei widget di input.

Problema: dentro una tabella scrollabile, i widget di editing standard
(``QComboBox``, ``QDateEdit``, gli spin box) catturano la rotella del
mouse e ne cambiano il valore. Passando il mouse sopra una riga mentre
si scorre l'elenco si finisce quindi per modificare dati senza volerlo —
e senza accorgersene, perche' l'attenzione e' sullo scorrimento.

Soluzione: questi widget non reagiscono mai alla rotella e **inoltrano
l'evento al primo contenitore scrollabile risalendo la gerarchia**
(``QAbstractScrollArea``: la QTableWidget, la QScrollArea del form, …).
Il valore resta modificabile con click, tastiera e freccette; la rotella
fa soltanto scorrere.

Perche' l'inoltro esplicito e non il semplice ``event.ignore()``: per un
widget messo in una cella con ``setCellWidget`` la propagazione
automatica di Qt non arriva al viewport della tabella, quindi la rotella
resterebbe semplicemente inerte — il valore non cambierebbe piu', ma la
lista non scorrerebbe. Inoltrando noi l'evento otteniamo entrambe le
cose, e marcandolo come accettato evitiamo che Qt lo propaghi una
seconda volta facendo scorrere il doppio.

L'evento viene dirottato anche quando il widget ha il focus: e' la
scelta piu' prevedibile per l'utente, che altrimenti dovrebbe ricordare
quale cella ha toccato per ultima per sapere se la rotella scrollera' o
cambiera' un dato.
"""

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QComboBox,
    QDateEdit,
    QDoubleSpinBox,
    QSpinBox,
)


def _scrollable_ancestor(widget) -> QAbstractScrollArea | None:
    """Primo contenitore scrollabile risalendo dai genitori di ``widget``."""
    parent = widget.parentWidget() if widget is not None else None
    while parent is not None:
        if isinstance(parent, QAbstractScrollArea):
            return parent
        parent = parent.parentWidget()
    return None


def _redirect_wheel(widget, event) -> None:
    """Gira l'evento rotella al contenitore scrollabile del widget."""
    area = _scrollable_ancestor(widget)
    if area is None:
        # Nessun contenitore scrollabile: lasciamo decidere a Qt, ma il
        # widget continua a non modificare il proprio valore.
        event.ignore()
        return
    QApplication.sendEvent(area.viewport(), event)
    # Gestito qui: impedisce a Qt di propagarlo di nuovo (doppio scroll).
    event.accept()


class _WheelToScrollAreaFilter(QObject):
    """Event filter per i widget di cui non abbiamo una sottoclasse."""

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Wheel:
            _redirect_wheel(watched, event)
            return True
        return super().eventFilter(watched, event)


# Istanza unica: l'event filter e' stateless, non serve una copia per widget.
_WHEEL_FILTER = _WheelToScrollAreaFilter()


def disable_wheel(widget):
    """Impedisce a ``widget`` di reagire alla rotella del mouse.

    Da usare sui widget che non hanno una sottoclasse ``QTNoWheel*``
    (o su widget di terze parti). Restituisce il widget per permettere
    l'uso inline.
    """
    if widget is not None:
        widget.installEventFilter(_WHEEL_FILTER)
        # Senza focus "forte" il widget verrebbe messo a fuoco dal solo
        # passaggio della rotella, riaprendo il problema da un'altra porta.
        widget.setFocusPolicy(Qt.StrongFocus)
    return widget


class _NoWheelMixin:
    """Dirotta la rotella sul contenitore scrollabile."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.StrongFocus)

    def wheelEvent(self, event):
        _redirect_wheel(self, event)


class QTNoWheelComboBox(_NoWheelMixin, QComboBox):
    pass


class QTNoWheelDateEdit(_NoWheelMixin, QDateEdit):
    pass


class QTNoWheelSpinBox(_NoWheelMixin, QSpinBox):
    pass


class QTNoWheelDoubleSpinBox(_NoWheelMixin, QDoubleSpinBox):
    pass
