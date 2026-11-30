import logging
import threading
import uuid
from collections import deque
from collections.abc import Callable

from .ports import LanguageModelUnavailable, ReportJobs
from .schemas import ReportJob, TopicsReport

logger = logging.getLogger("uvicorn.error")

Work = Callable[[Callable[[int, int], None]], TopicsReport]
ReasonOf = Callable[[Exception], str]


class InMemoryReportJobs(ReportJobs):
    """Fila em memória com um único trabalhador (thread daemon): um relatório de cada vez, na ordem do pedido.

    O estado vive só neste processo: um reinício da aplicação perde os pedidos em andamento (fora de escopo).
    """

    def __init__(self) -> None:
        self._changed = threading.Condition()  # a trava de todo o estado abaixo, e o aviso de trabalho novo
        self._jobs: dict[str, ReportJob] = {}
        self._queue: deque[tuple[str, Work, ReasonOf]] = deque()
        threading.Thread(target=self._work_forever, name="report-worker", daemon=True).start()

    def submit(self, work: Work, reason_of: ReasonOf) -> str:
        job_id = uuid.uuid4().hex
        with self._changed:
            self._jobs[job_id] = ReportJob(state="pending")
            self._queue.append((job_id, work, reason_of))
            self._changed.notify()
        return job_id

    def find(self, job_id: str) -> ReportJob | None:
        with self._changed:
            job = self._jobs.get(job_id)
            return job.model_copy(deep=True) if job else None

    def _work_forever(self) -> None:
        while True:
            with self._changed:
                while not self._queue:
                    self._changed.wait()
                job_id, work, reason_of = self._queue.popleft()
            try:
                self._run(job_id, work, reason_of)
            except Exception as error:
                # Falha na contabilidade, fora do trabalho: sem esta guarda a thread morreria e a fila pararia.
                logger.exception("Falha interna no trabalhador ao processar o relatório %s", job_id)
                with self._changed:
                    self._jobs[job_id] = ReportJob(state="failed", reason=reason_of(error))

    def _run(self, job_id: str, work: Work, reason_of: ReasonOf) -> None:
        def on_progress(done: int, total: int) -> None:
            # O pedido segue `pending` até o primeiro progresso: `running` sempre vem com `progress`.
            with self._changed:
                self._jobs[job_id] = ReportJob(state="running", progress=f"{done}/{total}")

        try:
            result = work(on_progress)
        except Exception as error:
            logger.exception("Falha ao gerar o relatório %s", job_id)
            with self._changed:
                self._jobs[job_id] = ReportJob(state="failed", reason=reason_of(error))
                if isinstance(error, LanguageModelUnavailable):
                    # Sem modelo (ou sem cota) para este pedido, os da fila esbarrariam no mesmo muro e a espera
                    # deles passaria dos 60 s: falham agora, com o mesmo motivo.
                    self._fail_queued(error)
        else:
            with self._changed:
                self._jobs[job_id] = ReportJob(state="done", report=result)

    def _fail_queued(self, error: Exception) -> None:
        while self._queue:
            queued_id, _, queued_reason_of = self._queue.popleft()
            self._jobs[queued_id] = ReportJob(state="failed", reason=queued_reason_of(error))
