import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
import uuid
import json
from api_client import get, post, ApiError, DEFAULT_BASE

PROFILE_DEFAULT = "Лаборант"


def new_cmd():
    return str(uuid.uuid4())


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("B — Диспетчер печати (лаборатория 3D-печати)")
        self.geometry("1280x780")
        self.minsize(1024, 700)
        self.profile = tk.StringVar(value=PROFILE_DEFAULT)
        self.shift = tk.StringVar(value="S1")
        self.status_var = tk.StringVar(value="Готово")
        self.version_var = tk.StringVar(value="v1")
        self.selected_order = None
        self.selected_case = None
        self._build_ui()
        self.refresh_all()

    def _build_ui(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="Профиль:").pack(side="left")
        prof = ttk.Combobox(top, textvariable=self.profile, values=["Лаборант", "Начальник смены"], width=18, state="readonly")
        prof.pack(side="left", padx=4)
        ttk.Label(top, text="Смена:").pack(side="left", padx=(10, 0))
        self.shift_cb = ttk.Combobox(top, textvariable=self.shift, width=8, state="readonly")
        self.shift_cb.pack(side="left", padx=4)
        ttk.Label(top, text="Версия правила:").pack(side="left", padx=(10, 0))
        ttk.Combobox(top, textvariable=self.version_var, values=["v1", "v2"], width=5, state="readonly").pack(side="left", padx=4)
        ttk.Button(top, text="Обновить", command=self.refresh_all).pack(side="left", padx=8)
        ttk.Button(top, text="Диагностика", command=self.show_diagnostics).pack(side="left", padx=4)
        ttk.Label(top, text=f"API: {DEFAULT_BASE}").pack(side="right")

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=8, pady=4)

        self.tab_plan = ttk.Frame(self.nb, padding=6)
        self.tab_case = ttk.Frame(self.nb, padding=6)
        self.tab_check = ttk.Frame(self.nb, padding=6)
        self.tab_history = ttk.Frame(self.nb, padding=6)
        self.nb.add(self.tab_plan, text="B1. План печати")
        self.nb.add(self.tab_case, text="B2. Разбор заявки")
        self.nb.add(self.tab_check, text="B3. Проверка и проведение")
        self.nb.add(self.tab_history, text="B4. История операции")

        self._build_plan_tab()
        self._build_case_tab()
        self._build_check_tab()
        self._build_history_tab()

        bottom = ttk.Frame(self, padding=6)
        bottom.pack(fill="x")
        ttk.Label(bottom, textvariable=self.status_var).pack(side="left")

    # ---------- B1 ----------
    def _build_plan_tab(self):
        f = self.tab_plan
        filt = ttk.Frame(f)
        filt.pack(fill="x", pady=(0, 6))
        ttk.Label(filt, text="Статус:").pack(side="left")
        self.filter_status = tk.StringVar(value="")
        ttk.Combobox(filt, textvariable=self.filter_status, width=12, values=["", "queued", "assigned", "printing", "done", "cancelled", "rework"], state="readonly").pack(side="left", padx=4)
        ttk.Label(filt, text="Принтер:").pack(side="left")
        self.filter_printer = tk.StringVar(value="")
        ttk.Combobox(filt, textvariable=self.filter_printer, width=6, values=["", "A", "B"], state="readonly").pack(side="left", padx=4)
        ttk.Label(filt, text="Поиск (код/модель):").pack(side="left")
        self.filter_q = tk.StringVar(value="")
        ttk.Entry(filt, textvariable=self.filter_q, width=20).pack(side="left", padx=4)
        ttk.Button(filt, text="Применить", command=self.refresh_orders).pack(side="left", padx=4)
        ttk.Button(filt, text="Сброс", command=self.reset_filters).pack(side="left", padx=2)
        self.count_var = tk.StringVar(value="Найдено: 0")
        ttk.Label(filt, textvariable=self.count_var).pack(side="right")

        cols = ("code", "model", "minutes", "status", "printer", "start", "end", "queue", "attempt")
        self.orders_tree = ttk.Treeview(f, columns=cols, show="headings", height=18)
        headings = {
            "code": "Код", "model": "Модель", "minutes": "Мин.", "status": "Статус",
            "printer": "Принтер", "start": "Начало", "end": "Конец", "queue": "Очередь", "attempt": "Попытка"
        }
        widths = {"code": 90, "model": 220, "minutes": 60, "status": 90, "printer": 70, "start": 70, "end": 70, "queue": 70, "attempt": 70}
        for c in cols:
            self.orders_tree.heading(c, text=headings[c])
            self.orders_tree.column(c, width=widths[c], anchor="center")
        self.orders_tree.pack(fill="both", expand=True)
        self.orders_tree.bind("<<TreeviewSelect>>", self.on_order_select)
        self.orders_tree.bind("<Double-1>", lambda e: self.open_selected_in_check())

        actions = ttk.Frame(f)
        actions.pack(fill="x", pady=6)
        ttk.Button(actions, text="Пересчитать план (F-04)", command=self.rebuild_plan).pack(side="left", padx=3)
        ttk.Button(actions, text="Начать печать", command=self.start_selected).pack(side="left", padx=3)
        ttk.Button(actions, text="Отменить заказ", command=self.cancel_selected).pack(side="left", padx=3)
        ttk.Button(actions, text="Завершить (Ф-02)", command=self.complete_selected).pack(side="left", padx=3)
        ttk.Button(actions, text="Импорт CSV (Ф-08)", command=self.import_csv).pack(side="left", padx=3)
        ttk.Button(actions, text="Открыть в B3", command=self.open_selected_in_check).pack(side="left", padx=3)
        ttk.Button(actions, text="Простой (Ф-06)", command=self.add_downtime_dialog).pack(side="left", padx=3)
        ttk.Button(actions, text="Перенос хвоста (Ф-07)", command=self.transfer_tail_dialog).pack(side="left", padx=3)
        ttk.Button(actions, text="Экспорт CSV (Ф-09)", command=self.export_report_dialog).pack(side="left", padx=3)

        self.plan_info = tk.Text(f, height=6, wrap="word")
        self.plan_info.pack(fill="x")
        self.plan_info.insert("1.0", "Здесь отображается результат последнего пересчёта плана.\n")
        self.plan_info.configure(state="disabled")

    # ---------- B2 ----------
    def _build_case_tab(self):
        f = self.tab_case
        top = ttk.Frame(f)
        top.pack(fill="x", pady=(0, 6))
        ttk.Button(top, text="Обновить заявки", command=self.refresh_cases).pack(side="left")
        ttk.Label(top, text="  (заявки из A: принять / вернуть / передать в C)").pack(side="left")

        cols = ("case_id", "status", "version", "author", "model", "copies", "minutes")
        self.cases_tree = ttk.Treeview(f, columns=cols, show="headings", height=12)
        for c, t, w in [("case_id","Case ID",160),("status","Статус",110),("version","Версия",60),("author","Автор",120),("model","Модель",180),("copies","Тираж",70),("minutes","Мин/копия",80)]:
            self.cases_tree.heading(c, text=t); self.cases_tree.column(c, width=w, anchor="center")
        self.cases_tree.pack(fill="both", expand=True)
        self.cases_tree.bind("<<TreeviewSelect>>", self.on_case_select)

        mid = ttk.Frame(f)
        mid.pack(fill="x", pady=6)
        ttk.Button(mid, text="Принять", command=lambda: self.review_case("accept")).pack(side="left", padx=3)
        ttk.Button(mid, text="Вернуть на правку", command=lambda: self.review_case("return")).pack(side="left", padx=3)
        ttk.Button(mid, text="Передать в C", command=lambda: self.review_case("to_c")).pack(side="left", padx=3)
        ttk.Button(mid, text="Отклонить", command=lambda: self.review_case("reject")).pack(side="left", padx=3)

        ttk.Label(f, text="Детали заявки / причина возврата:").pack(anchor="w")
        self.case_detail = tk.Text(f, height=10, wrap="word")
        self.case_detail.pack(fill="both", expand=False)

    # ---------- B3 ----------
    def _build_check_tab(self):
        f = self.tab_check
        form = ttk.LabelFrame(f, text="Проверка и проведение (выбранный заказ)", padding=8)
        form.pack(fill="x")
        self.b3_code = tk.StringVar()
        self.b3_status = tk.StringVar()
        self.b3_printer = tk.StringVar()
        self.b3_reason = tk.StringVar()
        self.b3_actual = tk.StringVar()

        row = 0
        ttk.Label(form, text="Код заказа:").grid(row=row, column=0, sticky="w")
        ttk.Entry(form, textvariable=self.b3_code, width=20).grid(row=row, column=1, sticky="w", padx=4)
        ttk.Label(form, text="Статус:").grid(row=row, column=2, sticky="w")
        ttk.Entry(form, textvariable=self.b3_status, width=16, state="readonly").grid(row=row, column=3, sticky="w", padx=4)
        ttk.Label(form, text="Принтер:").grid(row=row, column=4, sticky="w")
        ttk.Entry(form, textvariable=self.b3_printer, width=8, state="readonly").grid(row=row, column=5, sticky="w", padx=4)
        row += 1
        ttk.Label(form, text="Факт. длительность, мин (для Ф-02):").grid(row=row, column=0, sticky="w", pady=4)
        ttk.Entry(form, textvariable=self.b3_actual, width=10).grid(row=row, column=1, sticky="w", padx=4)
        ttk.Label(form, text="Причина / примечание:").grid(row=row, column=2, sticky="w")
        ttk.Entry(form, textvariable=self.b3_reason, width=40).grid(row=row, column=3, columnspan=3, sticky="we", padx=4)

        btns = ttk.Frame(form)
        btns.grid(row=2, column=0, columnspan=6, sticky="w", pady=6)
        ttk.Button(btns, text="Загрузить по коду", command=self.load_order_to_b3).pack(side="left", padx=3)
        ttk.Button(btns, text="Начать", command=self.start_from_b3).pack(side="left", padx=3)
        ttk.Button(btns, text="Завершить (факт. длит.)", command=self.complete_from_b3).pack(side="left", padx=3)
        ttk.Button(btns, text="Отменить", command=self.cancel_from_b3).pack(side="left", padx=3)
        ttk.Button(btns, text="Пересчитать план смены", command=self.rebuild_plan).pack(side="left", padx=3)

        ttk.Label(f, text="Результат / ошибки (поле подсвечивается текстом, ввод сохраняется):").pack(anchor="w", pady=(8,0))
        self.b3_msg = tk.Text(f, height=12, wrap="word")
        self.b3_msg.pack(fill="both", expand=True)

    # ---------- B4 ----------
    def _build_history_tab(self):
        f = self.tab_history
        top = ttk.Frame(f)
        top.pack(fill="x", pady=(0,6))
        ttk.Label(top, text="Объект:").pack(side="left")
        self.hist_type = tk.StringVar(value="order")
        ttk.Combobox(top, textvariable=self.hist_type, values=["order","case","shift","import"], width=10, state="readonly").pack(side="left", padx=4)
        ttk.Label(top, text="ID:").pack(side="left")
        self.hist_id = tk.StringVar()
        ttk.Entry(top, textvariable=self.hist_id, width=20).pack(side="left", padx=4)
        ttk.Button(top, text="Показать", command=self.refresh_history).pack(side="left", padx=4)
        ttk.Button(top, text="Последние события", command=lambda: self.refresh_history(all_recent=True)).pack(side="left", padx=4)

        cols = ("no","ts","actor","obj","action","result","reason")
        self.hist_tree = ttk.Treeview(f, columns=cols, show="headings")
        for c,t,w in [("no","№",50),("ts","Время (UTC)",190),("actor","Профиль",120),("obj","Объект",140),("action","Действие",140),("result","Итог",80),("reason","Причина/состояние",360)]:
            self.hist_tree.heading(c, text=t); self.hist_tree.column(c, width=w, anchor="w")
        self.hist_tree.pack(fill="both", expand=True)

    # ---------- actions ----------
    def set_status(self, msg):
        self.status_var.set(msg)
        self.update_idletasks()

    def api_call(self, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ApiError as e:
            messagebox.showerror("Ошибка API", f"{e.message}\nКод: {e.code}")
            self.set_status(f"Ошибка: {e.message}")
            return None

    def refresh_all(self):
        self.refresh_shifts()
        self.refresh_orders()
        self.refresh_cases()
        self.refresh_history(all_recent=True)
        self.set_status("Данные обновлены.")

    def refresh_shifts(self):
        res = self.api_call(get, "/api/shifts")
        if not res: return
        codes = [s["code"] for s in res.get("items", [])]
        if codes:
            self.shift_cb["values"] = codes
            if self.shift.get() not in codes:
                self.shift.set(codes[0])

    def reset_filters(self):
        self.filter_status.set("")
        self.filter_printer.set("")
        self.filter_q.set("")
        self.refresh_orders()

    def refresh_orders(self):
        params = []
        if self.shift.get(): params.append(f"shift={self.shift.get()}")
        if self.filter_status.get(): params.append(f"status={self.filter_status.get()}")
        if self.filter_printer.get(): params.append(f"printer={self.filter_printer.get()}")
        if self.filter_q.get(): params.append(f"q={self.filter_q.get()}")
        path = "/api/orders" + ("?" + "&".join(params) if params else "")
        res = self.api_call(get, path)
        if not res: return
        items = res.get("items", [])
        sel = self.selected_order
        for i in self.orders_tree.get_children():
            self.orders_tree.delete(i)
        for o in items:
            self.orders_tree.insert("", "end", iid=o["code"], values=(
                o["code"], o["model"], o["minutes"], o["status"], o.get("printer_code") or "", o.get("start_min") if o.get("start_min") is not None else "",
                o.get("end_min") if o.get("end_min") is not None else "", o.get("queue_order",""), o.get("attempt_no",1)
            ))
        self.count_var.set(f"Найдено: {res.get('count', len(items))}")
        if sel and self.orders_tree.exists(sel):
            self.orders_tree.selection_set(sel)
            self.orders_tree.focus(sel)

    def on_order_select(self, _evt=None):
        sel = self.orders_tree.selection()
        if not sel: return
        self.selected_order = sel[0]
        self.b3_code.set(sel[0])

    def open_selected_in_check(self):
        if not self.selected_order:
            messagebox.showinfo("Выбор", "Выберите заказ в таблице.")
            return
        self.load_order_to_b3(self.selected_order)
        self.nb.select(self.tab_check)

    def load_order_to_b3(self, code=None):
        code = code or self.b3_code.get().strip()
        if not code:
            messagebox.showwarning("Поле", "Укажите код заказа.")
            return
        res = self.api_call(get, f"/api/orders/{code}")
        if not res: return
        o = res["item"]
        self.selected_order = o["code"]
        self.b3_code.set(o["code"])
        self.b3_status.set(o["status"])
        self.b3_printer.set(o.get("printer_code") or "")
        self.b3_msg.delete("1.0", "end")
        self.b3_msg.insert("1.0", json.dumps(o, ensure_ascii=False, indent=2))
        self.hist_type.set("order")
        self.hist_id.set(o["code"])
        self.refresh_history()

    def rebuild_plan(self):
        res = self.api_call(post, "/api/plan/rebuild", {
            "shift_code": self.shift.get(), "actor": self.profile.get(), "version": self.version_var.get(),
            "command_id": new_cmd(), "reason": "manual rebuild from B1"
        })
        if not res: return
        self._show_plan_result(res)
        self.refresh_orders()
        self.refresh_history(all_recent=True)

    def _show_plan_result(self, res):
        self.plan_info.configure(state="normal")
        self.plan_info.delete("1.0", "end")
        if not res.get("ok"):
            self.plan_info.insert("1.0", f"ОШИБКА: {res.get('error')}\n{json.dumps(res, ensure_ascii=False, indent=2)}")
        else:
            lines = [f"План пересчитан. Смена {res.get('shift_code')}, версия правила {res.get('version')}, конец на минуте {res.get('end_minute')}."]
            for a in res.get("assignments", []):
                lines.append(f"  {a['order_code']}: принтер {a['printer']} {a['start_min']}-{a['end_min']} мин")
            if res.get("first_overflow"):
                fo = res["first_overflow"]
                lines.append(f"⚠ Первый заказ, не помещающийся в смену: {fo['order_code']} (конец {fo['end_min']} мин)")
            self.plan_info.insert("1.0", "\n".join(lines))
        self.plan_info.configure(state="disabled")

    def start_selected(self):
        code = self.selected_order or self.b3_code.get().strip()
        if not code: return messagebox.showinfo("Выбор", "Выберите заказ.")
        res = self.api_call(post, "/api/orders/start", {"order_code": code, "actor": self.profile.get(), "command_id": new_cmd()})
        if not res: return
        self.set_status(f"Заказ {code} переведён в печать." if res.get("ok") else f"Ошибка: {res.get('error')}")
        self.refresh_orders(); self.load_order_to_b3(code)

    def start_from_b3(self):
        self.selected_order = self.b3_code.get().strip()
        self.start_selected()

    def cancel_selected(self):
        code = self.selected_order or self.b3_code.get().strip()
        if not code: return messagebox.showinfo("Выбор", "Выберите заказ.")
        if not messagebox.askyesno("Подтверждение", f"Отменить заказ {code}? Будет выполнен пересчёт плана."):
            return
        res = self.api_call(post, "/api/orders/cancel", {"order_code": code, "actor": self.profile.get(), "command_id": new_cmd(), "rebuild": True, "version": self.version_var.get()})
        if not res: return
        if res.get("ok"):
            self.set_status(f"Заказ {code} отменён, план пересчитан.")
            if res.get("plan"): self._show_plan_result(res["plan"])
        else:
            self.set_status(f"Ошибка: {res.get('error')}")
        self.refresh_orders(); self.load_order_to_b3(code)

    def cancel_from_b3(self):
        self.selected_order = self.b3_code.get().strip()
        self.cancel_selected()

    def complete_selected(self):
        code = self.selected_order or self.b3_code.get().strip()
        if not code: return messagebox.showinfo("Выбор", "Выберите заказ.")
        val = simpledialog.askstring("Фактическая длительность", f"Фактическая длительность для {code} (минуты, целое > 0).\nОставьте пустым = по плану.", parent=self)
        if val is None: return
        actual = None
        if val.strip():
            if not val.strip().isdigit() or int(val.strip()) <= 0:
                messagebox.showerror("Поле", "Фактическая длительность должна быть положительным целым числом. Ввод сохранён.")
                return
            actual = int(val.strip())
        res = self.api_call(post, "/api/orders/complete", {"order_code": code, "actor": self.profile.get(), "command_id": new_cmd(), "actual_minutes": actual, "version": self.version_var.get()})
        if not res: return
        if res.get("ok"):
            msg = f"Заказ {code} завершён. Факт: {res.get('fact_minutes')} мин."
            if res.get("first_overflow"):
                fo = res["first_overflow"]
                msg += f" Первый не поместившийся: {fo['order_code']} (конец {fo['end_min']})."
            self.set_status(msg)
            if res.get("plan"): self._show_plan_result(res["plan"])
        else:
            self.set_status(f"Ошибка: {res.get('error')}")
        self.refresh_orders(); self.load_order_to_b3(code)

    def complete_from_b3(self):
        self.selected_order = self.b3_code.get().strip()
        val = self.b3_actual.get().strip()
        if not self.selected_order:
            messagebox.showwarning("Поле", "Укажите код заказа."); return
        actual = None
        if val:
            if not val.isdigit() or int(val) <= 0:
                messagebox.showerror("Поле", "Фактическая длительность должна быть положительным целым числом минут."); return
            actual = int(val)
        res = self.api_call(post, "/api/orders/complete", {"order_code": self.selected_order, "actor": self.profile.get(), "command_id": new_cmd(), "actual_minutes": actual, "version": self.version_var.get()})
        if not res: return
        self.b3_msg.delete("1.0", "end")
        self.b3_msg.insert("1.0", json.dumps(res, ensure_ascii=False, indent=2))
        if res.get("ok") and res.get("plan"): self._show_plan_result(res["plan"])
        self.refresh_orders(); self.load_order_to_b3(self.selected_order)

    def import_csv(self):
        if self.profile.get() != "Начальник смены":
            messagebox.showwarning("Права", "Импорт подтверждает профиль 'Начальник смены'. Переключите профиль.")
            return
        path = filedialog.askopenfilename(title="Выберите CSV (UTF-8, ;)", filetypes=[("CSV files","*.csv"), ("All files","*.*")])
        if not path: return
        try:
            text = open(path, "r", encoding="utf-8-sig").read()
        except Exception as e:
            messagebox.showerror("Файл", f"Не удалось прочитать файл: {e}")
            return
        # preview
        lines = [l for l in text.splitlines() if l.strip()]
        preview = "\n".join(lines[:6])
        if not messagebox.askyesno("Предпросмотр импорта", f"Файл: {path}\nСмена: {self.shift.get()}\nПервые строки:\n{preview}\n\nПодтвердить импорт?"):
            return
        res = self.api_call(post, "/api/orders/import", {
            "shift_code": self.shift.get(), "csv_text": text, "filename": path.split("/")[-1].split("\\")[-1],
            "actor": self.profile.get(), "command_id": new_cmd()
        })
        if not res: return
        if res.get("ok"):
            messagebox.showinfo("Импорт", f"Импортировано: {res.get('accepted')} строк.")
        else:
            msg = res.get("error", "Ошибка")
            if res.get("errors"):
                msg += "\n" + "\n".join([f"Строка {e['line']}, поле {e['field']}: {e['reason']}" for e in res["errors"][:10]])
            if res.get("conflicts"):
                msg += "\n" + "\n".join([f"Строка {c['line']}, код {c['code']}: {c['reason']}" for c in res["conflicts"][:10]])
            messagebox.showerror("Импорт отклонён", msg)
        self.refresh_orders(); self.refresh_history(all_recent=True)

    # ---------- cases ----------
    def refresh_cases(self):
        res = self.api_call(get, "/api/cases?kind=print_request")
        if not res: return
        for i in self.cases_tree.get_children():
            self.cases_tree.delete(i)
        for c in res.get("items", []):
            p = c.get("payload", {})
            self.cases_tree.insert("", "end", iid=c["case_id"], values=(c["case_id"], c["status"], c["version"], c.get("author_profile",""), p.get("model",""), p.get("copies",""), p.get("minutes_per_copy","")))
        # keep selection
        if self.selected_case and self.cases_tree.exists(self.selected_case):
            self.cases_tree.selection_set(self.selected_case)

    def on_case_select(self, _evt=None):
        sel = self.cases_tree.selection()
        if not sel: return
        self.selected_case = sel[0]
        res = self.api_call(get, f"/api/cases/{self.selected_case}")
        if not res: return
        self.case_detail.delete("1.0", "end")
        self.case_detail.insert("1.0", json.dumps(res["item"], ensure_ascii=False, indent=2))

    def review_case(self, action):
        if not self.selected_case:
            messagebox.showinfo("Выбор", "Выберите заявку."); return
        # get current version
        res = self.api_call(get, f"/api/cases/{self.selected_case}")
        if not res: return
        case = res["item"]
        reason = None
        if action in ("return", "reject"):
            reason = simpledialog.askstring("Причина", "Укажите причину:", parent=self)
            if reason is None: return
        payload = {
            "command_id": new_cmd(), "case_id": case["case_id"], "expected_version": case["version"],
            "actor": self.profile.get(), "action": action, "reason": reason
        }
        res2 = self.api_call(post, "/api/cases/review", payload)
        if not res2: return
        if res2.get("ok"):
            messagebox.showinfo("Готово", f"Статус: {res2.get('new_status')}")
        else:
            messagebox.showerror("Ошибка", res2.get("error", "Ошибка"))
        self.refresh_cases(); self.refresh_history(all_recent=True)

    # ---------- history / diag ----------
    def refresh_history(self, all_recent=False):
        if all_recent:
            res = self.api_call(get, "/api/events?limit=200")
        else:
            t = self.hist_type.get().strip()
            i = self.hist_id.get().strip()
            if not i:
                messagebox.showinfo("Поле", "Укажите ID объекта."); return
            res = self.api_call(get, f"/api/events?object_type={t}&object_id={i}&limit=200")
        if not res: return
        for i in self.hist_tree.get_children(): self.hist_tree.delete(i)
        for e in res.get("items", []):
            reason = e.get("reason") or ""
            state = ""
            if e.get("new_state"): state = e.get("new_state")
            self.hist_tree.insert("", "end", values=(e.get("event_no"), e.get("ts"), e.get("actor_profile"), f"{e.get('object_type')}:{e.get('object_id')}", e.get("action"), e.get("result"), (reason + (" | " + state if state else ""))[:300]))

    def show_diagnostics(self):
        res = self.api_call(get, "/api/health")
        if not res: return
        messagebox.showinfo("Диагностика B", json.dumps(res, ensure_ascii=False, indent=2))


    def add_downtime_dialog(self):
        if self.profile.get() != "Начальник смены":
            messagebox.showwarning("Права", "Операция Ф-06 доступна только профилю 'Начальник смены'.")
            return
        printer = simpledialog.askstring("Ф-06 Простой", "Принтер (A/B):", parent=self)
        if not printer: return
        printer = printer.strip().upper()
        if printer not in ("A","B"):
            messagebox.showerror("Поле", "Принтер должен быть A или B."); return
        from_s = simpledialog.askstring("Ф-06 Простой", "Недоступен с минуты (целое >=0):", parent=self)
        to_s = simpledialog.askstring("Ф-06 Простой", "Недоступен до минуты (целое >=0):", parent=self)
        reason = simpledialog.askstring("Ф-06 Простой", "Причина простоя:", parent=self) or ""
        if from_s is None or to_s is None: return
        if not from_s.strip().isdigit() or not to_s.strip().isdigit():
            messagebox.showerror("Поле", "Минуты должны быть целыми неотрицательными числами."); return
        res = self.api_call(post, "/api/downtime/add", {
            "shift_code": self.shift.get(), "printer_code": printer, "from_min": int(from_s), "to_min": int(to_s),
            "reason": reason, "actor": self.profile.get(), "command_id": new_cmd(), "apply_rebuild": True, "version": self.version_var.get()
        })
        if not res: return
        if res.get("ok"):
            if res.get("plan"): self._show_plan_result(res["plan"])
            messagebox.showinfo("Ф-06", f"Простой добавлен: {printer} {from_s}-{to_s}. План пересчитан для не начатых.")
        else:
            messagebox.showerror("Ф-06", res.get("error","Ошибка"))
        self.refresh_orders(); self.refresh_history(all_recent=True)

    def transfer_tail_dialog(self):
        if self.profile.get() != "Начальник смены":
            messagebox.showwarning("Права", "Операция Ф-07 доступна только профилю 'Начальник смены'.")
            return
        next_shift = simpledialog.askstring("Ф-07 Перенос хвоста", "Код следующей смены (например S2):", initialvalue="S2", parent=self)
        if not next_shift: return
        if not messagebox.askyesno("Подтверждение", f"Перенести не начатые заказы, не помещающиеся в смену {self.shift.get()}, в начало {next_shift}?"):
            return
        res = self.api_call(post, "/api/plan/transfer_tail", {
            "shift_code": self.shift.get(), "next_shift_code": next_shift.strip(), "actor": self.profile.get(),
            "command_id": new_cmd(), "version": self.version_var.get()
        })
        if not res: return
        if res.get("ok"):
            moved = res.get("moved", [])
            blocked = res.get("blocked", [])
            msg = f"Перенесено: {len(moved)}. Заблокировано (дольше полной смены): {len(blocked)}."
            if moved:
                msg += "\n" + "\n".join([f"{m['order_code']}: {m['from_shift']}->{m['to_shift']}" for m in moved[:10]])
            if blocked:
                msg += "\nБлок: " + ", ".join([b['order_code'] for b in blocked])
            messagebox.showinfo("Ф-07", msg)
            if res.get("plan_from"): self._show_plan_result(res["plan_from"])
        else:
            messagebox.showerror("Ф-07", res.get("error","Ошибка"))
        self.refresh_orders(); self.refresh_history(all_recent=True)

    def export_report_dialog(self):
        if self.profile.get() != "Начальник смены":
            messagebox.showwarning("Права", "Экспорт сводки доступен профилю 'Начальник смены'.")
            return
        code = simpledialog.askstring("Ф-09 Экспорт", "Код сохранённого фильтра (пусто = текущий отбор B1):", parent=self)
        params = {
            "actor": self.profile.get(),
            "use_snapshot": "1",
        }
        if code and code.strip():
            params["filter_code"] = code.strip()
        else:
            params["shift"] = self.shift.get()
            if self.filter_status.get(): params["status"] = self.filter_status.get()
            if self.filter_printer.get(): params["printer"] = self.filter_printer.get()
            if self.filter_q.get(): params["q"] = self.filter_q.get()
        # build query
        from urllib.parse import urlencode
        path = "/api/report/export?" + urlencode(params)
        res = self.api_call(get, path)
        if not res: return
        csv_text = res.get("csv_text", "")
        save_path = filedialog.asksaveasfilename(title="Сохранить report.csv", defaultextension=".csv", initialfile="report.csv", filetypes=[("CSV","*.csv")])
        if not save_path: return
        try:
            with open(save_path, "w", encoding="utf-8-sig", newline="") as f:
                f.write(csv_text)
            messagebox.showinfo("Экспорт", f"Сохранено: {save_path}\nСтрок: {res.get('row_count')}")
        except Exception as e:
            messagebox.showerror("Файл", f"Не удалось сохранить: {e}")

if __name__ == "__main__":
    app = App()
    app.mainloop()
