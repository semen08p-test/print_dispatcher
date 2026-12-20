import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
import json
import uuid
from api_client import get, post, ApiError, DEFAULT_BASE


def new_cmd():
    return str(uuid.uuid4())


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("C — Пост контроля качества (лаборатория 3D-печати)")
        self.geometry("1250x760")
        self.minsize(1024, 700)
        self.profile = tk.StringVar(value="Контролёр изделий")
        self.shift = tk.StringVar(value="S1")
        self.status_var = tk.StringVar(value="Готово")
        self.selected_order = None
        self._build_ui()
        self.refresh_all()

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

    def _build_ui(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="Профиль:").pack(side="left")
        ttk.Entry(top, textvariable=self.profile, width=20, state="readonly").pack(side="left", padx=4)
        ttk.Label(top, text="Смена:").pack(side="left", padx=(10, 0))
        self.shift_cb = ttk.Combobox(top, textvariable=self.shift, width=8, state="readonly")
        self.shift_cb.pack(side="left", padx=4)
        ttk.Button(top, text="Обновить", command=self.refresh_all).pack(side="left", padx=8)
        ttk.Label(top, text=f"API: {DEFAULT_BASE}").pack(side="right")

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=8, pady=4)
        self.tab_release = ttk.Frame(self.nb, padding=8)
        self.tab_measure = ttk.Frame(self.nb, padding=8)
        self.tab_reprint = ttk.Frame(self.nb, padding=8)
        self.tab_losses = ttk.Frame(self.nb, padding=8)
        self.nb.add(self.tab_release, text="C1. Выпуск")
        self.nb.add(self.tab_measure, text="C2. Карта замеров")
        self.nb.add(self.tab_reprint, text="C3. Повторная печать")
        self.nb.add(self.tab_losses, text="C4. Потери времени")
        self._build_c1(); self._build_c2(); self._build_c3(); self._build_c4()

        bottom = ttk.Frame(self, padding=6)
        bottom.pack(fill="x")
        ttk.Label(bottom, textvariable=self.status_var).pack(side="left")

    def _build_c1(self):
        f = self.tab_release
        top = ttk.Frame(f)
        top.pack(fill="x", pady=(0,6))
        ttk.Label(top, text="Принтер:").pack(side="left")
        self.c1_printer = tk.StringVar(value="")
        ttk.Combobox(top, textvariable=self.c1_printer, values=["", "A", "B"], width=6, state="readonly").pack(side="left", padx=4)
        self.c1_only_unchecked = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Только не проверенные", variable=self.c1_only_unchecked).pack(side="left", padx=8)
        ttk.Button(top, text="Показать", command=self.refresh_releases).pack(side="left", padx=4)
        self.c1_count = tk.StringVar(value="Найдено: 0")
        ttk.Label(top, textvariable=self.c1_count).pack(side="right")

        # F-09 summary/filter row
        f9 = ttk.Frame(f)
        f9.pack(fill="x", pady=(0,6))
        ttk.Button(f9, text="Сводка по отбору (Ф-09)", command=self.show_report_summary).pack(side="left", padx=3)
        ttk.Button(f9, text="Сохранить отбор (код)", command=self.save_filter_dialog).pack(side="left", padx=3)
        ttk.Button(f9, text="Загрузить сохранённый отбор", command=self.load_filter_dialog).pack(side="left", padx=3)
        self.c1_summary = tk.StringVar(value="Сводка: —")
        ttk.Label(f9, textvariable=self.c1_summary).pack(side="left", padx=10)

        cols = ("code","model","copy","attempt","status","printer","start","end","checks","last")
        self.release_tree = ttk.Treeview(f, columns=cols, show="headings", height=16)
        for c,t,w in [("code","Заказ",140),("model","Модель",180),("copy","Копия",60),("attempt","Попытка",70),("status","Статус",90),("printer","Принтер",70),("start","Начало",70),("end","Конец",70),("checks","Проверок",70),("last","Последний",80)]:
            self.release_tree.heading(c,text=t); self.release_tree.column(c,width=w,anchor="center")
        self.release_tree.pack(fill="both", expand=True)
        self.release_tree.bind("<<TreeviewSelect>>", self.on_release_select)
        ttk.Button(f, text="Открыть в карте замеров (C2)", command=self.open_in_measure).pack(anchor="w", pady=6)

    def _build_c2(self):
        f = self.tab_measure
        form = ttk.LabelFrame(f, text="Запись замера (Ф-15)", padding=8)
        form.pack(fill="x")
        self.m_order = tk.StringVar(); self.m_value = tk.StringVar(); self.m_lower = tk.StringVar()
        self.m_upper = tk.StringVar(); self.m_unit = tk.StringVar(value="mm"); self.m_note = tk.StringVar()
        self.m_base = tk.StringVar(value="1")
        fields = [("Код заказа", self.m_order, 18), ("Факт. размер", self.m_value, 10), ("Нижняя граница", self.m_lower, 10),
                  ("Верхняя граница", self.m_upper, 10), ("Единица", self.m_unit, 6), ("Версия основания", self.m_base, 6)]
        for i,(lab,var,w) in enumerate(fields):
            ttk.Label(form, text=lab+":").grid(row=0, column=i*2, sticky="w", padx=3)
            ttk.Entry(form, textvariable=var, width=w).grid(row=0, column=i*2+1, sticky="w", padx=3)
        ttk.Label(form, text="Примечание:").grid(row=1, column=0, sticky="w", padx=3, pady=4)
        ttk.Entry(form, textvariable=self.m_note, width=70).grid(row=1, column=1, columnspan=7, sticky="w", padx=3, pady=4)
        btns = ttk.Frame(form); btns.grid(row=2, column=0, columnspan=12, sticky="w", pady=6)
        ttk.Button(btns, text="Сохранить результат проверки", command=self.save_measure).pack(side="left", padx=4)
        ttk.Button(btns, text="Загрузить заказ", command=self.load_order_details).pack(side="left", padx=4)

        self.measure_msg = tk.StringVar(value="Отклонение будет рассчитано автоматически.")
        ttk.Label(f, textvariable=self.measure_msg, foreground="#333").pack(anchor="w", pady=4)
        ttk.Label(f, text="Детали заказа / проверки:").pack(anchor="w")
        self.measure_detail = tk.Text(f, height=16, wrap="word")
        self.measure_detail.pack(fill="both", expand=True)

    def _build_c3(self):
        f = self.tab_reprint
        ttk.Label(f, text="Повторная печать: отправить только бракованную копию на повтор (Ф-17).").pack(anchor="w")
        top = ttk.Frame(f); top.pack(fill="x", pady=6)
        ttk.Label(top, text="Код заказа:").pack(side="left")
        self.r_order = tk.StringVar()
        ttk.Entry(top, textvariable=self.r_order, width=20).pack(side="left", padx=4)
        ttk.Label(top, text="Причина/основание:").pack(side="left")
        self.r_reason = tk.StringVar()
        ttk.Entry(top, textvariable=self.r_reason, width=40).pack(side="left", padx=4)
        ttk.Button(top, text="Отправить на повтор", command=self.send_rework).pack(side="left", padx=6)

        cols = ("code","model","copy","attempt","status","last_pass","deviation")
        self.rework_tree = ttk.Treeview(f, columns=cols, show="headings", height=14)
        for c,t,w in [("code","Заказ",160),("model","Модель",180),("copy","Копия",70),("attempt","Попытка",70),("status","Статус",100),("last_pass","Последний итог",100),("deviation","Отклонение",100)]:
            self.rework_tree.heading(c,text=t); self.rework_tree.column(c,width=w,anchor="center")
        self.rework_tree.pack(fill="both", expand=True)
        ttk.Button(f, text="Обновить список брака/повторов", command=self.refresh_rework).pack(anchor="w", pady=6)

    def _build_c4(self):
        f = self.tab_losses
        ttk.Label(f, text="Потери времени по моделям (минуты брака = сумма минут заказов с браком).").pack(anchor="w")
        ttk.Button(f, text="Обновить сводку", command=self.refresh_losses).pack(anchor="w", pady=4)
        cols = ("model","checks","defects","defect_minutes")
        self.loss_tree = ttk.Treeview(f, columns=cols, show="headings", height=10)
        for c,t,w in [("model","Модель",240),("checks","Проверок",100),("defects","Брак (шт.)",100),("defect_minutes","Потери (мин)",120)]:
            self.loss_tree.heading(c,text=t); self.loss_tree.column(c,width=w,anchor="center")
        self.loss_tree.pack(fill="x")
        ttk.Label(f, text="Детали (неудачные попытки по выбранной модели):").pack(anchor="w", pady=(10,2))
        self.loss_detail = tk.Text(f, height=12, wrap="word")
        self.loss_detail.pack(fill="both", expand=True)
        self.loss_tree.bind("<<TreeviewSelect>>", self.show_loss_details)

    def refresh_all(self):
        res = self.api_call(get, "/api/shifts")
        if res:
            codes = [s["code"] for s in res.get("items", [])]
            if codes:
                self.shift_cb["values"] = codes
                if self.shift.get() not in codes: self.shift.set(codes[0])
        self.refresh_releases()
        self.refresh_rework()
        self.refresh_losses()
        self.set_status("Данные обновлены.")

    def refresh_releases(self):
        printer = self.c1_printer.get().strip()
        unchecked = "1" if self.c1_only_unchecked.get() else "0"
        path = f"/api/quality/releases?only_unchecked={unchecked}"
        if printer: path += f"&printer={printer}"
        res = self.api_call(get, path)
        if not res: return
        items = res.get("items", [])
        sel = self.selected_order
        for i in self.release_tree.get_children(): self.release_tree.delete(i)
        for o in items:
            lp = o.get("last_pass")
            lp_txt = "" if lp is None else ("Годен" if lp else "Брак")
            self.release_tree.insert("", "end", iid=o["code"], values=(o["code"], o.get("model",""), o.get("copy_no",""), o.get("attempt_no",1), o.get("status",""), o.get("printer_code","") or "", o.get("start_min",""), o.get("end_min",""), o.get("checks_count",0), lp_txt))
        self.c1_count.set(f"Найдено: {len(items)}")
        if sel and self.release_tree.exists(sel):
            self.release_tree.selection_set(sel)

    def on_release_select(self, _evt=None):
        sel = self.release_tree.selection()
        if not sel: return
        self.selected_order = sel[0]
        self.m_order.set(sel[0])
        self.r_order.set(sel[0])

    def open_in_measure(self):
        if not self.selected_order:
            messagebox.showinfo("Выбор", "Выберите заказ в C1."); return
        self.load_order_details(self.selected_order)
        self.nb.select(self.tab_measure)

    def load_order_details(self, code=None):
        code = code or self.m_order.get().strip() or self.selected_order
        if not code:
            messagebox.showwarning("Поле", "Укажите код заказа."); return
        res = self.api_call(get, f"/api/orders/{code}")
        if not res: return
        item = res["item"]
        self.selected_order = code
        self.m_order.set(code)
        self.r_order.set(code)
        self.measure_detail.delete("1.0", "end")
        self.measure_detail.insert("1.0", json.dumps(item, ensure_ascii=False, indent=2))
        # convenience: show deviation summary
        checks = item.get("quality_checks", [])
        if checks:
            last = checks[-1]
            self.measure_msg.set(f"Последняя проверка: {'Годен' if last.get('is_pass') else 'Брак'}, отклонение={last.get('deviation')}, попытка={last.get('attempt_no')}")
        else:
            self.measure_msg.set("Проверок ещё не было.")

    def save_measure(self):
        code = self.m_order.get().strip()
        if not code:
            messagebox.showwarning("Поле", "Укажите код заказа."); return
        try:
            mv = float(self.m_value.get().strip().replace(",", "."))
            lo = float(self.m_lower.get().strip().replace(",", "."))
            hi = float(self.m_upper.get().strip().replace(",", "."))
            base_v = int(self.m_base.get().strip() or "1")
        except Exception:
            messagebox.showerror("Проверка ввода", "Размер, границы и версия основания должны быть числами. Ввод сохранён.")
            return
        if lo > hi:
            messagebox.showerror("Проверка ввода", "Нижняя граница не может быть больше верхней. Ввод сохранён.")
            return
        # preview deviation (F-15 / UI)
        dev = 0.0
        if mv < lo: dev = mv - lo
        elif mv > hi: dev = mv - hi
        is_pass = lo <= mv <= hi
        if not messagebox.askyesno("Подтверждение", f"Заказ {code}\nРазмер: {mv} {self.m_unit.get()}\nДопуск: [{lo}; {hi}]\nОтклонение: {dev}\nРезультат: {'ГОДЕН' if is_pass else 'БРАК'}\n\nСохранить?"):
            return
        res = self.api_call(post, "/api/quality/record", {
            "command_id": new_cmd(),
            "order_code": code,
            "actor": self.profile.get(),
            "measured_value": mv,
            "unit": self.m_unit.get().strip() or "mm",
            "lower_bound": lo,
            "upper_bound": hi,
            "note": self.m_note.get().strip() or None,
            "base_version": base_v,
        })
        if not res: return
        if res.get("ok"):
            self.set_status(f"Проверка сохранена: {'Годен' if res.get('is_pass') else 'Брак'}, отклонение {res.get('deviation')}")
            self.measure_msg.set(f"Сохранено. {'Годен' if res.get('is_pass') else 'Брак'}. Отклонение: {res.get('deviation')}.")
        else:
            messagebox.showerror("Ошибка", res.get("error", "Не удалось сохранить"))
        self.load_order_details(code)
        self.refresh_releases(); self.refresh_rework(); self.refresh_losses()

    def send_rework(self):
        code = self.r_order.get().strip()
        if not code:
            messagebox.showwarning("Поле", "Укажите код заказа."); return
        reason = self.r_reason.get().strip() or None
        # only defect cases should be sent; warn but allow explicit action
        det = self.api_call(get, f"/api/orders/{code}")
        if not det: return
        checks = det.get("item", {}).get("quality_checks", [])
        last = checks[-1] if checks else None
        if not last or last.get("is_pass"):
            if not messagebox.askyesno("Предупреждение", "Последняя проверка не зафиксирована как брак. Всё равно отправить на повтор?"):
                return
        if not messagebox.askyesno("Подтверждение", f"Отправить {code} на повторную печать? Будет создана новая попытка для той же копии."):
            return
        res = self.api_call(post, "/api/quality/rework", {
            "command_id": new_cmd(),
            "order_code": code,
            "actor": self.profile.get(),
            "base_version": int(self.m_base.get().strip() or "1"),
            "reason": reason,
        })
        if not res: return
        if res.get("ok"):
            messagebox.showinfo("Готово", f"Заказ {code} отправлен на повтор. Попытка: {res.get('new_attempt')}, статус: {res.get('new_status')}.")
        else:
            messagebox.showerror("Ошибка", res.get("error", "Не удалось"))
        self.refresh_all()
        self.load_order_details(code)

    def refresh_rework(self):
        res = self.api_call(get, "/api/quality/releases")
        if not res: return
        for i in self.rework_tree.get_children(): self.rework_tree.delete(i)
        for o in res.get("items", []):
            # show items that are rework/failed or have attempts > 1
            lp = o.get("last_pass")
            is_defect = (lp == 0)
            if is_defect or int(o.get("attempt_no") or 1) > 1 or o.get("status") == "rework":
                lp_txt = "" if lp is None else ("Годен" if lp else "Брак")
                # get deviation from detail lazily not necessary; keep simple
                self.rework_tree.insert("", "end", values=(o["code"], o.get("model",""), o.get("copy_no",""), o.get("attempt_no",1), o.get("status",""), lp_txt, ""))

    def refresh_losses(self):
        res = self.api_call(get, "/api/quality/summary")
        if not res: return
        for i in self.loss_tree.get_children(): self.loss_tree.delete(i)
        for row in res.get("items", []):
            self.loss_tree.insert("", "end", iid=row.get("model",""), values=(row.get("model",""), row.get("checks",0), row.get("defects",0), row.get("defect_minutes",0)))

    def show_loss_details(self, _evt=None):
        sel = self.loss_tree.selection()
        if not sel: return
        model = sel[0]
        res = self.api_call(get, "/api/orders?shift=" + self.shift.get())
        if not res: return
        lines = [f"Модель: {model}", "Неудачные попытки:"]
        for o in res.get("items", []):
            if o.get("model") != model: continue
            det = self.api_call(get, f"/api/orders/{o['code']}")
            if not det: continue
            for ch in det.get("item", {}).get("quality_checks", []):
                if not ch.get("is_pass"):
                    lines.append(f"- {o['code']} попытка {ch.get('attempt_no')} измерено={ch.get('measured_value')}{ch.get('unit','')} допуск=[{ch.get('lower_bound')};{ch.get('upper_bound')}] отклонение={ch.get('deviation')} примечание={ch.get('note') or ''}")
        self.loss_detail.delete("1.0","end")
        self.loss_detail.insert("1.0", "\n".join(lines) if len(lines) > 2 else "\n".join(lines + ["(нет брака)"]))


    def show_report_summary(self):
        filters = {
            "shift_code": self.shift.get(),
            "printer": self.c1_printer.get().strip() or None,
            "only_unchecked": self.c1_only_unchecked.get(),
        }
        # build query string
        from urllib.parse import urlencode
        params = {"shift": self.shift.get(), "only_unchecked": "1" if self.c1_only_unchecked.get() else "0"}
        if self.c1_printer.get().strip():
            params["printer"] = self.c1_printer.get().strip()
        res = self.api_call(get, "/api/report?" + urlencode(params))
        if not res: return
        report = res.get("report", {})
        rows = report.get("rows", [])
        total = len(rows)
        by_printer = {}
        delays = []
        for r in rows:
            p = r.get("printer_code") or "(не назначен)"
            by_printer.setdefault(p, {"count":0,"minutes":0,"max_end":None})
            by_printer[p]["count"] += 1
            by_printer[p]["minutes"] += int(r.get("minutes") or 0)
            end = r.get("end_min")
            if isinstance(end, int):
                by_printer[p]["max_end"] = end if by_printer[p]["max_end"] is None else max(by_printer[p]["max_end"], end)
            if isinstance(r.get("delay_min"), int):
                delays.append(r["delay_min"])
        parts = [f"Строк: {total}"]
        for p, v in sorted(by_printer.items()):
            me = v["max_end"] if v["max_end"] is not None else "-"
            parts.append(f"{p}: {v['count']} шт, {v['minutes']} мин, макс. конец {me}")
        if delays:
            parts.append(f"Задержка макс: {max(delays)} мин")
        self.c1_summary.set("Сводка: " + " | ".join(parts))
        # also show details
        lines = ["Сводка по отбору (Ф-09)", f"Фильтр: {params}", ""]
        for p, v in sorted(by_printer.items()):
            lines.append(f"Принтер {p}: заказов={v['count']}, рабочие минуты={v['minutes']}, макс. конец={v['max_end']}")
        lines.append("")
        lines.append("Строки:")
        for r in rows[:100]:
            lines.append(f"{r.get('order_code')} | {r.get('model')} | принтер {r.get('printer_code')} | {r.get('start_min')}-{r.get('end_min')} мин | задержка {r.get('delay_min')}")
        messagebox.showinfo("Сводка C (Ф-09)", "\n".join(lines[:60]))

    def save_filter_dialog(self):
        code = simpledialog.askstring("Сохранить отбор", "Код отбора (например F_SHIFT1_A):", parent=self)
        if not code: return
        payload = {
            "shift_code": self.shift.get(),
            "printer": self.c1_printer.get().strip() or None,
            "only_unchecked": bool(self.c1_only_unchecked.get()),
        }
        res = self.api_call(post, "/api/filters/save", {
            "command_id": new_cmd(), "code": code.strip(), "client": "C", "payload": payload, "actor": self.profile.get()
        })
        if not res: return
        if res.get("ok"):
            messagebox.showinfo("Фильтр", f"Отбор сохранён: {res.get('code')} (строк в снимке: {res.get('rows')}).")
        else:
            messagebox.showerror("Фильтр", res.get("error","Ошибка"))

    def load_filter_dialog(self):
        # list filters
        res = self.api_call(get, "/api/filters?client=C")
        if not res: return
        items = res.get("items", [])
        if not items:
            messagebox.showinfo("Фильтры", "Сохранённых отборов нет.")
            return
        codes = [i['code'] for i in items]
        code = simpledialog.askstring("Загрузить отбор", "Код отбора:\n" + "\n".join(codes[:20]), parent=self)
        if not code: return
        chosen = None
        for i in items:
            if i['code'] == code.strip():
                chosen = i; break
        if not chosen:
            messagebox.showerror("Фильтр", "Фильтр с таким кодом не найден.")
            return
        p = chosen.get('payload', {})
        self.shift.set(p.get('shift_code') or self.shift.get())
        self.c1_printer.set(p.get('printer') or "")
        self.c1_only_unchecked.set(bool(p.get('only_unchecked')))
        self.refresh_releases()
        self.show_report_summary()

if __name__ == "__main__":
    app = App()
    app.mainloop()
