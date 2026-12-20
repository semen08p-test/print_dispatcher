import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
import json
import uuid
from pathlib import Path
from api_client import get, post, ApiError, DEFAULT_BASE

DRAFTS_PATH = Path(__file__).resolve().parent / "a_drafts.json"


def load_drafts():
    if not DRAFTS_PATH.exists():
        return []
    try:
        return json.loads(DRAFTS_PATH.read_text(encoding='utf-8'))
    except Exception:
        return []


def save_drafts(drafts):
    DRAFTS_PATH.write_text(json.dumps(drafts, ensure_ascii=False, indent=2), encoding='utf-8')


def new_cmd():
    return str(uuid.uuid4())


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("A — Бюро заказов печати (лаборатория 3D-печати)")
        self.geometry("1250x760")
        self.minsize(1024, 700)
        self.profile = tk.StringVar(value="Автор модели")
        self.shift = tk.StringVar(value="S1")
        self.status_var = tk.StringVar(value="Готово")
        self.selected_case = None
        self.last_payload = None
        self._build_ui()
        self.refresh_all()

    def _build_ui(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="Профиль:").pack(side="left")
        ttk.Entry(top, textvariable=self.profile, width=18, state="readonly").pack(side="left", padx=4)
        ttk.Label(top, text="Смена:").pack(side="left", padx=(10, 0))
        self.shift_cb = ttk.Combobox(top, textvariable=self.shift, width=8, state="readonly")
        self.shift_cb.pack(side="left", padx=4)
        ttk.Button(top, text="Обновить", command=self.refresh_all).pack(side="left", padx=8)
        ttk.Label(top, text=f"API: {DEFAULT_BASE}").pack(side="right")

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=8, pady=4)
        self.tab_models = ttk.Frame(self.nb, padding=8)
        self.tab_batch = ttk.Frame(self.nb, padding=8)
        self.tab_deadlines = ttk.Frame(self.nb, padding=8)
        self.tab_rework = ttk.Frame(self.nb, padding=8)
        self.nb.add(self.tab_models, text="A1. Мои модели")
        self.nb.add(self.tab_batch, text="A2. Расчёт партии")
        self.nb.add(self.tab_deadlines, text="A3. Сроки выдачи")
        self.nb.add(self.tab_rework, text="A4. Повторные заказы")
        self._build_a1()
        self._build_a2()
        self._build_a3()
        self._build_a4()

        bottom = ttk.Frame(self, padding=6)
        bottom.pack(fill="x")
        ttk.Label(bottom, textvariable=self.status_var).pack(side="left")

    def api_call(self, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ApiError as e:
            messagebox.showerror("Ошибка API", f"{e.message}\nКод: {e.code}")
            self.set_status(f"Ошибка: {e.message}")
            return None

    def set_status(self, msg):
        self.status_var.set(msg)
        self.update_idletasks()

    def _build_a1(self):
        f = self.tab_models
        form = ttk.LabelFrame(f, text="Создать запрос на печать (Ф-12)", padding=8)
        form.pack(fill="x")
        self.a1_model = tk.StringVar(value="Корпус")
        self.a1_copies = tk.StringVar(value="3")
        self.a1_minutes = tk.StringVar(value="18")
        self.a1_promised = tk.StringVar(value="75")
        self.a1_case = tk.StringVar(value="")
        labels = [("Модель", self.a1_model, 24), ("Тираж (копий)", self.a1_copies, 8), ("Минут на копию", self.a1_minutes, 8), ("Срок готовности (минута смены)", self.a1_promised, 10)]
        for i, (lab, var, w) in enumerate(labels):
            ttk.Label(form, text=lab + ":").grid(row=0, column=i*2, sticky="w", padx=4, pady=4)
            ttk.Entry(form, textvariable=var, width=w).grid(row=0, column=i*2+1, sticky="w", padx=4, pady=4)
        ttk.Label(form, text="Case ID (пусто = создать новый):").grid(row=1, column=0, sticky="w", padx=4)
        ttk.Entry(form, textvariable=self.a1_case, width=28).grid(row=1, column=1, columnspan=2, sticky="w", padx=4)
        btns = ttk.Frame(form)
        btns.grid(row=2, column=0, columnspan=8, sticky="w", pady=6)
        ttk.Button(btns, text="Рассчитать партию (A2)", command=self.calc_batch).pack(side="left", padx=3)
        ttk.Button(btns, text="Отправить в B (создать дело)", command=self.send_case).pack(side="left", padx=3)
        ttk.Button(btns, text="Отправить исправление (новая редакция)", command=self.send_fix).pack(side="left", padx=3)
        ttk.Button(btns, text="Сохранить черновик локально", command=self.save_draft_local).pack(side="left", padx=3)
        ttk.Button(btns, text="Очистить форму", command=self.clear_a1).pack(side="left", padx=3)

        draft_frame = ttk.LabelFrame(f, text="Локальные черновики (P-08, сохраняются при перезапуске)", padding=6)
        draft_frame.pack(fill="x", pady=(8, 4))
        dtop = ttk.Frame(draft_frame); dtop.pack(fill="x")
        ttk.Button(dtop, text="Обновить черновики", command=self.refresh_drafts).pack(side="left", padx=3)
        ttk.Button(dtop, text="Загрузить черновик в форму", command=self.load_selected_draft).pack(side="left", padx=3)
        ttk.Button(dtop, text="Отправить выбранный черновик", command=self.send_selected_draft).pack(side="left", padx=3)
        ttk.Button(dtop, text="Удалить черновик", command=self.delete_selected_draft).pack(side="left", padx=3)
        self.drafts_tree = ttk.Treeview(draft_frame, columns=("draft_id","model","copies","minutes","promised","saved_at"), show="headings", height=4)
        for c,t,w in [("draft_id","Draft ID",180),("model","Модель",160),("copies","Тираж",60),("minutes","Мин/копия",80),("promised","Срок",70),("saved_at","Сохранён",180)]:
            self.drafts_tree.heading(c,text=t); self.drafts_tree.column(c,width=w,anchor="center")
        self.drafts_tree.pack(fill="x", pady=4)

        ttk.Label(f, text="Мои отправленные дела (выберите для просмотра/исправления):").pack(anchor="w", pady=(10, 2))
        cols = ("case_id", "status", "version", "model", "copies", "minutes", "promised")
        self.cases_tree = ttk.Treeview(f, columns=cols, show="headings", height=10)
        for c, t, w in [("case_id","Case ID",160),("status","Статус",110),("version","Версия",60),("model","Модель",180),("copies","Тираж",70),("minutes","Мин/копия",80),("promised","Срок (мин)",90)]:
            self.cases_tree.heading(c, text=t); self.cases_tree.column(c, width=w, anchor="center")
        self.cases_tree.pack(fill="both", expand=True)
        self.cases_tree.bind("<<TreeviewSelect>>", self.on_case_select)

    def _build_a2(self):
        f = self.tab_batch
        ttk.Label(f, text="Расчёт партии: задачи поштучно и суммарная потребность (Ф-10/A2).").pack(anchor="w")
        top = ttk.Frame(f)
        top.pack(fill="x", pady=4)
        self.batch_info = tk.StringVar(value="Нет расчёта")
        ttk.Label(top, textvariable=self.batch_info, font=("Segoe UI", 10, "bold")).pack(side="left")
        cols = ("copy", "task_code", "model", "minutes", "promised")
        self.batch_tree = ttk.Treeview(f, columns=cols, show="headings", height=12)
        for c, t, w in [("copy","Копия №",80),("task_code","Код задачи",220),("model","Модель",200),("minutes","Минут на копию",120),("promised","Срок готовности",120)]:
            self.batch_tree.heading(c, text=t); self.batch_tree.column(c, width=w, anchor="center")
        self.batch_tree.pack(fill="both", expand=True)
        ttk.Label(f, text="Измените тираж/минуты в A1 и нажмите 'Рассчитать партию' — таблица пересчитается.").pack(anchor="w", pady=4)

    def _build_a3(self):
        f = self.tab_deadlines
        ttk.Label(f, text="Сроки выдачи: сравнение обещанного срока с последней назначенной копией (Ф-10/A3).").pack(anchor="w")
        top = ttk.Frame(f)
        top.pack(fill="x", pady=4)
        ttk.Button(top, text="Проверить сроки по выбранному делу", command=self.check_deadlines).pack(side="left")
        self.deadline_info = tk.StringVar(value="")
        ttk.Label(top, textvariable=self.deadline_info).pack(side="left", padx=10)
        cols = ("order", "copy", "status", "printer", "start", "end", "promised", "late")
        self.deadline_tree = ttk.Treeview(f, columns=cols, show="headings", height=14)
        for c, t, w in [("order","Заказ/копия",180),("copy","№ копии",70),("status","Статус",90),("printer","Принтер",70),("start","Начало",70),("end","Конец",70),("promised","Срок",70),("late","Опоздание",90)]:
            self.deadline_tree.heading(c, text=t); self.deadline_tree.column(c, width=w, anchor="center")
        self.deadline_tree.pack(fill="both", expand=True)

    def _build_a4(self):
        f = self.tab_rework
        ttk.Label(f, text="Повторные заказы: какой брак стал основанием для повтора (Ф-10/A4).").pack(anchor="w")
        top = ttk.Frame(f)
        top.pack(fill="x", pady=4)
        ttk.Button(top, text="Обновить", command=self.refresh_rework).pack(side="left")
        cols = ("order", "model", "copy", "attempt", "status", "check", "deviation", "note")
        self.rework_tree = ttk.Treeview(f, columns=cols, show="headings", height=14)
        for c, t, w in [("order","Заказ",140),("model","Модель",160),("copy","Копия",60),("attempt","Попытка",70),("status","Статус",90),("check","Результат",90),("deviation","Отклонение",90),("note","Примечание/основание",260)]:
            self.rework_tree.heading(c, text=t); self.rework_tree.column(c, width=w, anchor="w")
        self.rework_tree.pack(fill="both", expand=True)

    def refresh_all(self):
        res = self.api_call(get, "/api/shifts")
        if res:
            codes = [s["code"] for s in res.get("items", [])]
            if codes:
                self.shift_cb["values"] = codes
                if self.shift.get() not in codes:
                    self.shift.set(codes[0])
        self.refresh_cases()
        self.refresh_rework()
        self.refresh_drafts()
        self.set_status("Данные обновлены.")

    def clear_a1(self):
        self.a1_case.set("")
        self.a1_model.set("")
        self.a1_copies.set("1")
        self.a1_minutes.set("")
        self.a1_promised.set("")

    def _read_form(self):
        model = self.a1_model.get().strip()
        copies_s = self.a1_copies.get().strip()
        minutes_s = self.a1_minutes.get().strip()
        promised_s = self.a1_promised.get().strip()
        if not model:
            raise ValueError("Поле 'Модель' обязательно.")
        if not copies_s.isdigit() or int(copies_s) <= 0:
            raise ValueError("Тираж должен быть положительным целым числом.")
        if not minutes_s.isdigit() or int(minutes_s) <= 0:
            raise ValueError("Минуты на копию должны быть положительным целым числом.")
        promised = None
        if promised_s:
            if not promised_s.isdigit() or int(promised_s) < 0:
                raise ValueError("Срок готовности должен быть неотрицательным целым числом минут.")
            promised = int(promised_s)
        return {
            "model": model,
            "copies": int(copies_s),
            "minutes_per_copy": int(minutes_s),
            "promised_minute": promised,
            "shift_code": self.shift.get(),
        }

    def calc_batch(self):
        try:
            p = self._read_form()
        except ValueError as e:
            messagebox.showerror("Проверка ввода", str(e))
            return
        self.last_payload = p
        for i in self.batch_tree.get_children():
            self.batch_tree.delete(i)
        case_hint = self.a1_case.get().strip() or "<новое дело>"
        total = p["copies"] * p["minutes_per_copy"]
        for i in range(1, p["copies"] + 1):
            self.batch_tree.insert("", "end", values=(i, f"{case_hint}-{i}", p["model"], p["minutes_per_copy"], p["promised_minute"] if p["promised_minute"] is not None else ""))
        self.batch_info.set(f"Модель: {p['model']} | тираж: {p['copies']} | минут/копия: {p['minutes_per_copy']} | итого: {total} мин")
        self.nb.select(self.tab_batch)
        self.set_status(f"Партия рассчитана: {p['copies']} копий, {total} минут.")

    def send_case(self):
        try:
            p = self._read_form()
        except ValueError as e:
            messagebox.showerror("Проверка ввода", str(e)); return
        case_id = self.a1_case.get().strip() or f"CASE-{uuid.uuid4().hex[:10].upper()}"
        payload = {
            "command_id": new_cmd(),
            "case_id": case_id,
            "kind": "print_request",
            "author": self.profile.get(),
            "payload": p,
        }
        res = self.api_call(post, "/api/cases/create", payload)
        if not res: return
        if res.get("ok"):
            self.a1_case.set(res["case_id"])
            messagebox.showinfo("Отправлено", f"Дело {res['case_id']} создано (версия {res['version']}, статус {res['status']}).")
            self.refresh_cases()
        else:
            messagebox.showerror("Ошибка", res.get("error", "Не удалось создать дело"))

    def send_fix(self):
        try:
            p = self._read_form()
        except ValueError as e:
            messagebox.showerror("Проверка ввода", str(e)); return
        case_id = self.a1_case.get().strip()
        if not case_id:
            messagebox.showwarning("Поле", "Укажите Case ID для исправления (выберите дело в списке).")
            return
        current = self.api_call(get, f"/api/cases/{case_id}")
        if not current: return
        case = current["item"]
        if case.get("status") not in ("returned", "draft_sent", "resent"):
            if not messagebox.askyesno("Статус", f"Текущий статус: {case.get('status')}. Всё равно отправить новую редакцию?"):
                return
        payload = {
            "command_id": new_cmd(),
            "case_id": case_id,
            "expected_version": case.get("version"),
            "author": self.profile.get(),
            "payload": p,
            "action": "fix_and_resend",
        }
        res = self.api_call(post, "/api/cases/update", payload)
        if not res: return
        if res.get("ok"):
            messagebox.showinfo("Исправление отправлено", f"Дело {case_id}: новая версия {res['version']}, статус {res['status']}.")
            self.refresh_cases()
        else:
            messagebox.showerror("Ошибка", res.get("error", "Не удалось обновить"))

    def refresh_cases(self):
        res = self.api_call(get, "/api/cases?kind=print_request")
        if not res: return
        sel = self.selected_case
        for i in self.cases_tree.get_children():
            self.cases_tree.delete(i)
        for c in res.get("items", []):
            p = c.get("payload", {})
            self.cases_tree.insert("", "end", iid=c["case_id"], values=(c["case_id"], c["status"], c["version"], p.get("model",""), p.get("copies",""), p.get("minutes_per_copy",""), p.get("promised_minute","")))
        if sel and self.cases_tree.exists(sel):
            self.cases_tree.selection_set(sel)

    def on_case_select(self, _evt=None):
        sel = self.cases_tree.selection()
        if not sel: return
        self.selected_case = sel[0]
        res = self.api_call(get, f"/api/cases/{self.selected_case}")
        if not res: return
        c = res["item"]
        p = c.get("payload", {})
        self.a1_case.set(c["case_id"])
        self.a1_model.set(str(p.get("model", "")))
        self.a1_copies.set(str(p.get("copies", "")))
        self.a1_minutes.set(str(p.get("minutes_per_copy", "")))
        self.a1_promised.set("" if p.get("promised_minute") is None else str(p.get("promised_minute")))
        # show detail in status
        self.set_status(f"Выбрано дело {c['case_id']} v{c['version']} ({c['status']}). Причина/события см. в B.")

    def check_deadlines(self):
        case_id = self.a1_case.get().strip() or self.selected_case
        if not case_id:
            messagebox.showinfo("Выбор", "Выберите дело."); return
        case_res = self.api_call(get, f"/api/cases/{case_id}")
        if not case_res: return
        case = case_res["item"]
        promised = (case.get("payload") or {}).get("promised_minute")
        orders_res = self.api_call(get, f"/api/orders?shift={self.shift.get()}")
        if not orders_res: return
        orders = [o for o in orders_res.get("items", []) if o.get("source_case_id") == case_id or str(o.get("code","")).startswith(case_id + "-")]
        for i in self.deadline_tree.get_children():
            self.deadline_tree.delete(i)
        if not orders:
            self.deadline_info.set("Для этого дела ещё нет созданных заказов в плане B.")
            return
        late_count = 0
        max_end = None
        for o in orders:
            end = o.get("end_min")
            if end is not None:
                max_end = end if max_end is None else max(max_end, end)
            late = ""
            if promised is not None and end is not None and int(end) > int(promised):
                late = f"+{int(end)-int(promised)} мин"
                late_count += 1
            self.deadline_tree.insert("", "end", values=(o["code"], o.get("copy_no",""), o.get("status",""), o.get("printer_code",""), o.get("start_min",""), end if end is not None else "", promised if promised is not None else "", late))
        msg = f"Копий: {len(orders)}. Обещано: {promised if promised is not None else 'не задано'}. Последний конец: {max_end if max_end is not None else 'не назначен'}."
        if promised is not None and max_end is not None:
            msg += " ОПАЗДЫВАЕТ." if max_end > int(promised) else " Укладывается."
        self.deadline_info.set(msg)

    def refresh_rework(self):
        res = self.api_call(get, f"/api/orders?shift={self.shift.get()}")
        if not res: return
        for i in self.rework_tree.get_children():
            self.rework_tree.delete(i)
        # show orders with attempt>1 or rework/defect indicators
        for o in res.get("items", []):
            if int(o.get("attempt_no") or 1) > 1 or o.get("status") == "rework":
                # fetch details for checks
                det = self.api_call(get, f"/api/orders/{o['code']}")
                checks = (det or {}).get("item", {}).get("quality_checks", [])
                last = checks[-1] if checks else None
                check_txt = ""
                dev = ""
                note = ""
                if last:
                    check_txt = "Годен" if last.get("is_pass") else "Брак"
                    dev = last.get("deviation", "")
                    note = last.get("note") or ""
                self.rework_tree.insert("", "end", values=(o["code"], o.get("model",""), o.get("copy_no",""), o.get("attempt_no",1), o.get("status",""), check_txt, dev, note))


    def save_draft_local(self):
        try:
            payload = self._read_form()
        except ValueError as e:
            messagebox.showerror("Проверка ввода", str(e))
            return
        drafts = load_drafts()
        draft = {
            "draft_id": self.a1_case.get().strip() or f"DRAFT-{uuid.uuid4().hex[:8].upper()}",
            "payload": payload,
            "saved_at": __import__('datetime').datetime.now().isoformat(timespec='seconds'),
        }
        # replace same draft_id
        drafts = [d for d in drafts if d.get('draft_id') != draft['draft_id']]
        drafts.insert(0, draft)
        save_drafts(drafts)
        self.a1_case.set(draft['draft_id'])
        self.refresh_drafts()
        self.set_status(f"Черновик сохранён локально: {draft['draft_id']}")

    def refresh_drafts(self):
        drafts = load_drafts()
        for i in self.drafts_tree.get_children():
            self.drafts_tree.delete(i)
        for d in drafts:
            p = d.get('payload', {})
            self.drafts_tree.insert('', 'end', iid=d.get('draft_id'), values=(d.get('draft_id'), p.get('model',''), p.get('copies',''), p.get('minutes_per_copy',''), p.get('promised_minute',''), d.get('saved_at','')))

    def load_selected_draft(self):
        sel = self.drafts_tree.selection()
        if not sel:
            messagebox.showinfo("Выбор", "Выберите черновик."); return
        draft_id = sel[0]
        drafts = load_drafts()
        d = next((x for x in drafts if x.get('draft_id') == draft_id), None)
        if not d:
            messagebox.showerror("Черновик", "Черновик не найден."); return
        p = d.get('payload', {})
        self.a1_case.set(d.get('draft_id',''))
        self.a1_model.set(str(p.get('model','')))
        self.a1_copies.set(str(p.get('copies','')))
        self.a1_minutes.set(str(p.get('minutes_per_copy','')))
        self.a1_promised.set('' if p.get('promised_minute') is None else str(p.get('promised_minute')))
        self.set_status(f"Черновик загружен: {draft_id}")

    def send_selected_draft(self):
        sel = self.drafts_tree.selection()
        if not sel:
            messagebox.showinfo("Выбор", "Выберите черновик."); return
        self.load_selected_draft()
        # send as new case if not existing on server
        case_id = self.a1_case.get().strip()
        try:
            existing = get(f"/api/cases/{case_id}")
        except ApiError:
            existing = None
        if existing and existing.get('ok'):
            self.send_fix()
        else:
            self.send_case()

    def delete_selected_draft(self):
        sel = self.drafts_tree.selection()
        if not sel:
            messagebox.showinfo("Выбор", "Выберите черновик."); return
        draft_id = sel[0]
        drafts = [d for d in load_drafts() if d.get('draft_id') != draft_id]
        save_drafts(drafts)
        self.refresh_drafts()
        self.set_status(f"Черновик удалён: {draft_id}")

if __name__ == "__main__":
    app = App()
    app.mainloop()
