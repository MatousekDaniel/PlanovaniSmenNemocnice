import json
import csv
import calendar
import multiprocessing as mp
import os
import queue
import random
import threading
import time
import tkinter as tk
from datetime import date, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

BASE = Path(__file__).resolve().parent
FILES = {"employees": BASE / "zamestnanci.json", "qualifications": BASE / "kvalifikace.json", "requirements": BASE / "pozadavky.json"}
LOG = BASE / "provoz.txt"


def load_data(kind):
    path = FILES[kind]
    if not path.exists():
        value = {"schema_version": 1, "items": []}
        save_data(kind, value)
        return value
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if value.get("schema_version") != 1 or not isinstance(value.get("items"), list):
            raise ValueError("Ocekavana struktura: schema_version 1 a items.")
        return value
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError(f"Nelze nacist {path.name}: {exc}") from exc


def save_data(kind, value):
    path = FILES[kind]
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def log_line(text):
    with LOG.open("a", encoding="utf-8") as file:
        file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} | {text}\n")


def clear_log():
    LOG.write_text("", encoding="utf-8")


def required_qualification(item):
    """Vrati dvojici nazev a pocet; puvodni textovy format znamena jeden kus."""
    if isinstance(item, str):
        return item, 1
    return item["name"], int(item.get("count", 1))


class CalendarPopup:
    """Tkinter kalendar bez externich knihoven; umi vybrat jeden i vice dnu."""
    MONTHS = ("leden", "únor", "březen", "duben", "květen", "červen", "červenec", "srpen", "září", "říjen", "listopad", "prosinec")

    def __init__(self, parent, callback, initial=None, selected=None, multiple=False):
        try:
            self.cursor = date.fromisoformat(initial) if initial else date.today()
        except ValueError:
            self.cursor = date.today()
        self.callback = callback
        self.selected = set(selected or [])
        self.multiple = multiple
        self.window = tk.Toplevel(parent)
        self.window.title("Vyberte datum")
        self.window.transient(parent)
        self.window.grab_set()
        self.header = ttk.Frame(self.window, padding=6)
        self.header.pack(fill="x")
        ttk.Button(self.header, text="◀", width=3, command=lambda: self.move_month(-1)).pack(side="left")
        self.month_label = ttk.Label(self.header, width=20, anchor="center")
        self.month_label.pack(side="left", expand=True)
        ttk.Button(self.header, text="▶", width=3, command=lambda: self.move_month(1)).pack(side="right")
        self.days = ttk.Frame(self.window, padding=(8, 0, 8, 5))
        self.days.pack()
        if multiple:
            ttk.Button(self.window, text="Použít vybrané dny", command=self.apply).pack(pady=(0, 8))
        self.draw()

    def move_month(self, amount):
        month = self.cursor.month + amount
        year = self.cursor.year
        if month < 1: month, year = 12, year - 1
        if month > 12: month, year = 1, year + 1
        self.cursor = self.cursor.replace(year=year, month=month, day=1)
        self.draw()

    def draw(self):
        self.month_label.config(text=f"{self.MONTHS[self.cursor.month - 1]} {self.cursor.year}")
        for child in self.days.winfo_children(): child.destroy()
        for column, label in enumerate(("Po", "Út", "St", "Čt", "Pá", "So", "Ne")):
            ttk.Label(self.days, text=label, width=4, anchor="center").grid(row=0, column=column, padx=1, pady=2)
        for row, week in enumerate(calendar.Calendar(firstweekday=0).monthdayscalendar(self.cursor.year, self.cursor.month), start=1):
            for column, number in enumerate(week):
                if number == 0:
                    ttk.Label(self.days, text="", width=4).grid(row=row, column=column, padx=1, pady=1)
                else:
                    chosen = date(self.cursor.year, self.cursor.month, number).isoformat()
                    label = f"✓{number}" if chosen in self.selected else str(number)
                    ttk.Button(self.days, text=label, width=4, command=lambda d=chosen: self.pick(d)).grid(row=row, column=column, padx=1, pady=1)

    def pick(self, chosen):
        if self.multiple:
            if chosen in self.selected: self.selected.remove(chosen)
            else: self.selected.add(chosen)
            self.draw()
        else:
            self.window.destroy()
            self.callback(chosen)

    def apply(self):
        self.callback(sorted(self.selected))
        self.window.destroy()


def make_prefix_tasks(slots, employees, depth=2):
    """Rozdeli prvni cast hledani na vic nez prekryvajicich se uloh."""
    by_id = {e["id"]: e for e in employees}
    employee_order = {e["id"]: i for i, e in enumerate(employees)}
    max_total = {e["id"]: e.get("max_shifts", 9999) for e in employees}
    tasks, chosen, counts = [], [], {e["id"]: 0 for e in employees}
    depth = min(depth, len(slots))

    def eligible(emp, slot):
        day, shift = slot[:2]
        day_text = day.isoformat()
        if day_text in emp.get("unavailable", {}) or shift == "nocni" and day_text in emp.get("no_night", []):
            return False
        if any(x[0] == day and x[2] == emp["id"] for x in chosen):
            return False
        if shift == "denni" and any(x[0] == day - timedelta(days=1) and x[1] == "nocni" and x[2] == emp["id"] for x in chosen):
            return False
        for other in chosen:
            if other[:2] == slot[:2]:
                other_emp = by_id[other[2]]
                if emp["id"] in other_emp.get("cannot_with", []) or other_emp["id"] in emp.get("cannot_with", []):
                    return False
        return True

    def visit(index):
        if index == depth:
            tasks.append(tuple(item[2] for item in chosen))
            return
        slot = slots[index]
        for emp in employees:
            ident = emp["id"]
            if counts[ident] >= max_total[ident] or not eligible(emp, slot):
                continue
            if index and slots[index - 1][:2] == slot[:2] and employee_order[ident] <= employee_order[chosen[-1][2]]:
                continue
            chosen.append((slot[0], slot[1], ident)); counts[ident] += 1
            visit(index + 1)
            counts[ident] -= 1; chosen.pop()

    visit(0)
    return tasks


def worker(worker_id, task_queue, slots, employees, demand, mode, limit, limit_counter, stop, pause, output, result_path):
    """Prohledava pridelenou frontu prefixu a zapisuje vysledky do vlastniho souboru."""
    found = checked = samples = 0
    by_id = {e["id"]: e for e in employees}
    employee_ids = [e["id"] for e in employees]
    employee_order = {e["id"]: i for i, e in enumerate(employees)}
    employee_index = {e["id"]: i for i, e in enumerate(employees)}
    max_total = {e["id"]: e.get("max_shifts", 9999) for e in employees}
    min_total = {e["id"]: e.get("min_shifts", 0) for e in employees}
    minimum_ids = [ident for ident in employee_ids if min_total[ident] > 0]
    qualified_ids = {}
    for emp in employees:
        for qualification in emp.get("qualifications", []):
            qualified_ids.setdefault(qualification, []).append(emp["id"])
    demand_by_shift = {(day, shift): items for day, shift, items in demand}
    shift_end = {}
    for i, slot in enumerate(slots): shift_end[slot[:2]] = i

    suffix_possible = [[0] * len(employees) for _ in range(len(slots) + 1)]
    for index in range(len(slots) - 1, -1, -1):
        suffix_possible[index] = suffix_possible[index + 1][:]
        day, shift = slots[index][:2]
        day_text = day.isoformat()
        for emp in employees:
            if day_text not in emp.get("unavailable", {}) and not (shift == "nocni" and day_text in emp.get("no_night", [])):
                suffix_possible[index][employee_index[emp["id"]]] += 1
    chosen = []
    chosen_by_shift = {}
    chosen_by_employee = {ident: [] for ident in employee_ids}
    worked_days = {ident: set() for ident in employee_ids}
    night_assignments = set()

    def add_assignment(slot, ident, counts):
        day, shift = slot[:2]
        assignment = (day, shift, ident)
        chosen.append(assignment)
        counts[ident] += 1
        chosen_by_shift.setdefault((day, shift), []).append(ident)
        chosen_by_employee[ident].append((day, shift))
        worked_days[ident].add(day)
        if shift == "nocni": night_assignments.add((day, ident))

    def remove_assignment(slot, ident, counts):
        day, shift = slot[:2]
        chosen.pop()
        counts[ident] -= 1
        chosen_by_shift[(day, shift)].pop()
        if not chosen_by_shift[(day, shift)]: del chosen_by_shift[(day, shift)]
        chosen_by_employee[ident].pop()
        worked_days[ident].remove(day)
        if shift == "nocni": night_assignments.remove((day, ident))

    def wait_if_paused():
        while pause.is_set() and not stop.is_set(): time.sleep(.1)

    def eligible(emp, slot):
        day, shift = slot[:2]
        day_text = day.isoformat()
        if day_text in emp.get("unavailable", {}) or shift == "nocni" and day_text in emp.get("no_night", []): return False
        if day in worked_days[emp["id"]]: return False
        if shift == "denni" and (day - timedelta(days=1), emp["id"]) in night_assignments: return False
        for other_id in chosen_by_shift.get(slot[:2], []):
            other_emp = by_id[other_id]
            if emp["id"] in other_emp.get("cannot_with", []) or other_id in emp.get("cannot_with", []): return False
        return True

    def shift_can_still_meet(day, shift, index, counts):
        requirements = demand_by_shift.get((day, shift), [])
        if not requirements: return True
        remaining_seats = shift_end[(day, shift)] - index
        assigned = chosen_by_shift.get((day, shift), [])
        slot = (day, shift, 0)
        for item in requirements:
            qualification, needed = required_qualification(item)
            qualified = sum(qualification in by_id[ident].get("qualifications", []) for ident in assigned)
            if qualified >= needed: continue
            possible = sum(
                counts[ident] < max_total[ident] and eligible(by_id[ident], slot)
                for ident in qualified_ids.get(qualification, [])
            )
            if qualified + min(possible, remaining_seats) < needed: return False
        return True

    def complete_ok(counts):
        if any(counts[ident] < min_total[ident] for ident in minimum_ids): return False
        for emp in employees:
            allowed = emp.get("can_with", [])
            for own_day, own_shift in chosen_by_employee[emp["id"]]:
                team = chosen_by_shift[(own_day, own_shift)]
                if allowed and not any(other_id in allowed for other_id in team): return False
            for other_id in emp.get("must_with", []):
                for own_day, own_shift in chosen_by_employee[emp["id"]]:
                    if other_id not in chosen_by_shift.get((own_day, own_shift), []): return False
        for day, shift, requirements in demand:
            if (day, shift) not in shift_end:
                for item in requirements:
                    _, needed = required_qualification(item)
                    if needed > 0: return False
        return True

    def save_solution(file):
        nonlocal found, samples
        if mode == "LIMIT":
            with limit_counter.get_lock():
                if limit_counter.value >= limit: return False
                next_number = limit_counter.value + 1
                record = {"worker": worker_id, "number": found + 1, "assignments": [[d.isoformat(), shift, ident] for d, shift, ident in chosen]}
                file.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
                found += 1
                limit_counter.value = next_number
                if found % 100 == 0 or next_number >= limit: file.flush()
                if next_number >= limit: stop.set()
        else:
            found += 1
            record = {"worker": worker_id, "number": found, "assignments": [[d.isoformat(), shift, ident] for d, shift, ident in chosen]}
            file.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        if samples < 1:
            output.put(("sample", worker_id, found, list(chosen)))
            samples += 1
        return True

    def search(index, counts, file):
        nonlocal found, checked
        if stop.is_set(): return
        wait_if_paused()
        if stop.is_set(): return
        if any(counts[ident] + suffix_possible[index][employee_index[ident]] < min_total[ident] for ident in minimum_ids): return
        if index == len(slots):
            checked += 1
            if complete_ok(counts): save_solution(file)
            if checked % 10000 == 0: output.put(("progress", worker_id, checked, found))
            return
        slot = slots[index]
        if mode == "ALL":
            candidates = employee_ids
        else:
            candidates = sorted(employee_ids, key=lambda ident: (counts[ident], employee_order[ident]))
        for ident in candidates:
            if stop.is_set(): return
            if index and slots[index - 1][:2] == slot[:2] and employee_order[ident] <= employee_order[chosen[-1][2]]: continue
            emp = by_id[ident]
            if counts[ident] >= max_total[ident] or not eligible(emp, slot): continue
            add_assignment(slot, ident, counts)
            valid = shift_can_still_meet(slot[0], slot[1], index, counts)
            if valid: search(index + 1, counts, file)
            remove_assignment(slot, ident, counts)

    with open(result_path, "w", encoding="utf-8") as file:
        while not stop.is_set():
            task = task_queue.get()
            if task is None: break
            chosen.clear(); chosen_by_shift.clear(); night_assignments.clear()
            for ident in employee_ids:
                chosen_by_employee[ident].clear(); worked_days[ident].clear()
            counts = {ident: 0 for ident in employee_ids}
            prefix_valid = True
            for index, ident in enumerate(task):
                slot = slots[index]
                if counts[ident] >= max_total[ident] or not eligible(by_id[ident], slot):
                    prefix_valid = False; break
                add_assignment(slot, ident, counts)
                if not shift_can_still_meet(slot[0], slot[1], index, counts):
                    prefix_valid = False; break
            if prefix_valid: search(len(task), counts, file)
        file.flush()
    output.put(("done", worker_id, checked, found, result_path))


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Plánování služeb lékařů")
        self.geometry("1050x720")
        self.minsize(850, 580)
        self.lock_file = None
        try:
            self.acquire_lock()
        except OSError:
            messagebox.showerror("Aplikace už běží", "Tato datová složka už je otevřená v jiné instanci plánovače.")
            if self.lock_file: self.lock_file.close()
            self.destroy()
            return
        try:
            clear_log()
            self.data = {k: load_data(k) for k in FILES}
        except (OSError, ValueError) as exc:
            messagebox.showerror("Chyba dat", str(exc))
            if self.lock_file: self.lock_file.close()
            self.destroy()
            return
        self.ctx = mp.get_context("spawn")
        self.processes, self.stop_event, self.pause_event, self.output = [], None, None, None
        self.running = False
        self.solutions = 0
        self.run_state = "Připraveno"
        self.make_ui()
        self.refresh_all()
        self.protocol("WM_DELETE_WINDOW", self.close)

    def make_ui(self):
        bar = ttk.Frame(self, padding=8)
        bar.pack(fill="x")
        ttk.Label(bar, text="Od:").pack(side="left")
        week_start = date.today() - timedelta(days=date.today().weekday())
        self.start_var = tk.StringVar(value=week_start.isoformat())
        ttk.Entry(bar, textvariable=self.start_var, width=12).pack(side="left", padx=4)
        ttk.Button(bar, text="Kalendář", command=lambda: CalendarPopup(self, self.start_var.set, self.start_var.get())).pack(side="left")
        ttk.Label(bar, text="Do:").pack(side="left", padx=(12, 0))
        self.end_var = tk.StringVar(value=(week_start + timedelta(days=6)).isoformat())
        ttk.Entry(bar, textvariable=self.end_var, width=12).pack(side="left", padx=4)
        ttk.Button(bar, text="Kalendář", command=lambda: CalendarPopup(self, self.end_var.set, self.end_var.get())).pack(side="left")
        ttk.Label(bar, text="Procesy:").pack(side="left", padx=(12, 0))
        self.workers_var = tk.IntVar(value=max(1, (mp.cpu_count() or 2) - 1))
        ttk.Spinbox(bar, from_=1, to=max(1, mp.cpu_count() or 2), textvariable=self.workers_var, width=4).pack(side="left", padx=4)
        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True, padx=8, pady=4)
        self.emp_tab, self.qual_tab, self.req_tab, self.results_tab = (ttk.Frame(self.tabs, padding=8) for _ in range(4))
        for tab, title in ((self.emp_tab, "Lékaři"), (self.qual_tab, "Kvalifikace"), (self.req_tab, "Potřeba směn"), (self.results_tab, "Výsledky a log")):
            self.tabs.add(tab, text=title)
        self.make_employees(); self.make_qualifications(); self.make_requirements(); self.make_results()
        controls = ttk.Frame(self, padding=8); controls.pack(fill="x")
        ttk.Label(controls, text="Režim:").pack(side="left")
        self.mode = tk.StringVar(value="LIMIT")
        ttk.Combobox(controls, textvariable=self.mode, values=("ALL", "LIMIT", "TIMEOUT"), state="readonly", width=9).pack(side="left", padx=4)
        self.amount = tk.StringVar(value="10")
        ttk.Entry(controls, textvariable=self.amount, width=8).pack(side="left", padx=4)
        ttk.Label(controls, text="počet řešení / sekund (ALL nevyužívá)").pack(side="left", padx=4)
        self.start_btn = ttk.Button(controls, text="Spustit", command=self.start); self.start_btn.pack(side="left", padx=(14, 4))
        self.pause_btn = ttk.Button(controls, text="Pauza", command=self.pause, state="disabled"); self.pause_btn.pack(side="left", padx=4)
        self.resume_btn = ttk.Button(controls, text="RESUME", command=self.resume, state="disabled"); self.resume_btn.pack(side="left", padx=4)
        ttk.Button(controls, text="Restart", command=self.restart).pack(side="left", padx=4)
        ttk.Button(controls, text="Ukončit výpočet", command=self.cancel).pack(side="left", padx=4)
        self.status = tk.StringVar(value="Připraveno. Výpočet se spustí až tlačítkem Spustit.")
        ttk.Label(self, textvariable=self.status, relief="sunken", anchor="w", padding=5).pack(fill="x", side="bottom")

    def make_employees(self):
        columns = ("name", "qual", "no_night", "unavailable", "cannot", "must", "can", "limits")
        table = ttk.Frame(self.emp_tab)
        table.pack(fill="both", expand=True)
        self.emp_tree = ttk.Treeview(table, columns=columns, show="headings")
        settings = (("name", "Jméno", 150), ("qual", "Kvalifikace", 220), ("no_night", "Nemůže noční", 200), ("unavailable", "Nemůže pracovat (důvod)", 300), ("cannot", "Nesmí s", 180), ("must", "Musí s", 180), ("can", "Může jen s", 180), ("limits", "Min / max služeb", 130))
        for col, title, width in settings:
            self.emp_tree.heading(col, text=title); self.emp_tree.column(col, width=width)
        y_scroll = ttk.Scrollbar(table, orient="vertical", command=self.emp_tree.yview)
        x_scroll = ttk.Scrollbar(table, orient="horizontal", command=self.emp_tree.xview)
        self.emp_tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)
        self.emp_tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        table.rowconfigure(0, weight=1); table.columnconfigure(0, weight=1)
        self.emp_tree.bind("<Double-1>", self.open_employee_from_double_click)
        row = ttk.Frame(self.emp_tab); row.pack(fill="x", pady=8)
        ttk.Button(row, text="Přidat lékaře", command=self.add_employee).pack(side="left", padx=3)
        ttk.Button(row, text="Upravit vybraného", command=self.edit_employee).pack(side="left", padx=3)
        ttk.Button(row, text="Odebrat vybraného", command=self.remove_employee).pack(side="left", padx=3)
        ttk.Label(self.emp_tab, text="V tabulce jsou všechna nastavení lékaře; další sloupce zobrazíte spodním vodorovným posuvníkem. Dvojklikem otevřete úpravu.").pack(anchor="w")

    def make_qualifications(self):
        self.qual_tree = ttk.Treeview(self.qual_tab, columns=("name",), show="headings"); self.qual_tree.heading("name", text="Kvalifikace"); self.qual_tree.pack(fill="both", expand=True)
        row = ttk.Frame(self.qual_tab); row.pack(fill="x", pady=8)
        ttk.Button(row, text="Přidat", command=self.add_qualification).pack(side="left", padx=3)
        ttk.Button(row, text="Odebrat vybranou", command=self.remove_qualification).pack(side="left", padx=3)
        ttk.Label(self.qual_tab, text="Kvalifikace přidávejte před přiřazením k lékařům a směnám.").pack(anchor="w")

    def make_requirements(self):
        ttk.Label(self.req_tab, text="Každý řádek určuje den a typ směny, počet míst na směně a požadovaný počet lékařů pro každou kvalifikaci.", wraplength=900).pack(anchor="w", pady=(0, 8))
        self.req_tree = ttk.Treeview(self.req_tab, columns=("date", "shift", "count", "quals"), show="headings")
        for col, title, width in (("date", "Datum", 130), ("shift", "Směna", 130), ("count", "Lékařů na směně", 110), ("quals", "Kvalifikace a jejich počet", 500)):
            self.req_tree.heading(col, text=title); self.req_tree.column(col, width=width)
        self.req_tree.pack(fill="both", expand=True)
        self.req_tree.bind("<Double-1>", self.open_requirement_from_double_click)
        row = ttk.Frame(self.req_tab); row.pack(fill="x", pady=8)
        ttk.Button(row, text="Vygenerovat prázdné dny období", command=self.generate_requirements).pack(side="left", padx=3)
        ttk.Button(row, text="Přidat / upravit řádek", command=self.edit_requirement).pack(side="left", padx=3)
        ttk.Button(row, text="Odebrat vybraný", command=self.remove_requirement).pack(side="left", padx=3)

    def make_results(self):
        self.results_note = tk.StringVar(value="Spusťte hledání. Tabulka ukazuje vzorek; všechny rozpisy se ukládají do souborů výsledků.")
        ttk.Label(self.results_tab, textvariable=self.results_note, wraplength=900).pack(anchor="w", pady=(0, 5))
        self.result_tree = ttk.Treeview(self.results_tab, columns=("solution", "date", "shift", "people"), show="headings", height=12)
        for col, title, width in (("solution", "Řešení", 75), ("date", "Datum", 130), ("shift", "Směna", 130), ("people", "Lékaři", 600)):
            self.result_tree.heading(col, text=title); self.result_tree.column(col, width=width)
        self.result_tree.pack(fill="both", expand=True)
        self.export_button = ttk.Button(self.results_tab, text="Exportovat výsledky do CSV", command=self.export_csv, state="disabled")
        self.export_button.pack(anchor="e", pady=4)
        ttk.Label(self.results_tab, text="Poslední události (úplný záznam je v provoz.txt):").pack(anchor="w", pady=(8, 2))
        self.log_box = tk.Text(self.results_tab, height=8, state="disabled"); self.log_box.pack(fill="both", expand=True)
        self.refresh_log()

    def refresh_log(self):
        if not hasattr(self, "log_box"): return
        try:
            with LOG.open("rb") as file:
                file.seek(0, os.SEEK_END)
                file.seek(max(0, file.tell() - 65536))
                lines = file.read().decode("utf-8", errors="replace").splitlines()[-80:]
        except OSError:
            lines = []
        self.log_box.config(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.insert("end", "\n".join(lines))
        self.log_box.see("end")
        self.log_box.config(state="disabled")

    def refresh_all(self):
        for tree in (self.emp_tree, self.qual_tree, self.req_tree):
            tree.delete(*tree.get_children())
        name_by_id = {employee["id"]: employee["name"] for employee in self.data["employees"]["items"]}
        for e in self.data["employees"]["items"]:
            unavailable = "; ".join(f"{day}: {reason}" for day, reason in sorted(e.get("unavailable", {}).items()))
            relation_names = lambda field: ", ".join(name_by_id[ident] for ident in e.get(field, []) if ident in name_by_id)
            values = (
                e["name"],
                ", ".join(e.get("qualifications", [])),
                ", ".join(e.get("no_night", [])),
                unavailable,
                relation_names("cannot_with"),
                relation_names("must_with"),
                relation_names("can_with"),
                f"{e.get('min_shifts', 0)} / {e.get('max_shifts', '∞')}",
            )
            self.emp_tree.insert("", "end", iid=e["id"], values=values)
        for q in self.data["qualifications"]["items"]:
            self.qual_tree.insert("", "end", iid=q["name"], values=(q["name"],))
        for i, r in enumerate(self.data["requirements"]["items"]):
            labels = [f"{required_qualification(q)[0]} × {required_qualification(q)[1]}" for q in r.get("qualifications", [])]
            self.req_tree.insert("", "end", iid=str(i), values=(r["date"], r["shift"], r["count"], ", ".join(labels)))

    def persist(self, kind):
        save_data(kind, self.data[kind]); log_line(f"Uložena konfigurace {FILES[kind].name}.")

    def add_qualification(self):
        name = simpledialog.askstring("Kvalifikace", "Název kvalifikace:", parent=self)
        if name and name.strip():
            name = name.strip()
            if any(q["name"].casefold() == name.casefold() for q in self.data["qualifications"]["items"]):
                messagebox.showerror("Duplicitní název", "Tato kvalifikace už existuje."); return
            self.data["qualifications"]["items"].append({"name": name}); self.persist("qualifications"); self.refresh_all()

    def remove_qualification(self):
        selected = self.qual_tree.selection()
        if not selected: return
        name = selected[0]
        for e in self.data["employees"]["items"]:
            e["qualifications"] = [q for q in e.get("qualifications", []) if q != name]
        for r in self.data["requirements"]["items"]:
            r["qualifications"] = [q for q in r.get("qualifications", []) if required_qualification(q)[0] != name]
        self.data["qualifications"]["items"] = [q for q in self.data["qualifications"]["items"] if q["name"] != name]
        for kind in FILES: self.persist(kind)
        self.refresh_all()

    def add_employee(self):
        self.employee_dialog()

    def edit_employee(self):
        selected = self.emp_tree.selection()
        if selected:
            emp = next(e for e in self.data["employees"]["items"] if e["id"] == selected[0])
            self.employee_dialog(emp)

    def open_employee_from_double_click(self, event):
        row = self.emp_tree.identify_row(event.y)
        if row:
            self.emp_tree.selection_set(row)
            self.edit_employee()
            return "break"

    def employee_dialog(self, existing=None):
        win = tk.Toplevel(self); win.title("Lékař"); win.transient(self); win.grab_set()
        fields = {}
        specs = [("Jméno", "name", ""), ("Kvalifikace (oddělené čárkou)", "qualifications", ""), ("Dny bez noční (data oddělená čárkou)", "no_night", ""), ("Nedostupnost date=důvod; date=důvod", "unavailable", ""), ("Nesmí pracovat s (jména čárkou)", "cannot_with", ""), ("Musí pracovat s (jména čárkou)", "must_with", ""), ("Může pracovat jen při přítomnosti někoho z (jména)", "can_with", ""), ("Minimum služeb", "min_shifts", "0"), ("Maximum služeb (prázdné = bez limitu)", "max_shifts", "")]
        for i, (label, key, default) in enumerate(specs):
            ttk.Label(win, text=label).grid(row=i, column=0, sticky="w", padx=8, pady=4)
            if existing:
                if key in ("qualifications", "no_night", "cannot_with", "must_with", "can_with"):
                    value = ", ".join(existing.get(key, []))
                elif key == "unavailable": value = "; ".join(f"{d}={reason}" for d, reason in existing.get(key, {}).items())
                else: value = str(existing.get(key, ""))
            else: value = default
            var = tk.StringVar(value=value); fields[key] = var
            if key == "qualifications":
                entry = ttk.Entry(win, textvariable=var, width=30); entry.grid(row=i, column=1, sticky="w", padx=8, pady=4)
                selected_qualification = tk.StringVar()
                choices = [q["name"] for q in self.data["qualifications"]["items"]]
                combo = ttk.Combobox(win, textvariable=selected_qualification, values=choices, state="readonly", width=22)
                combo.grid(row=i, column=2, padx=4, pady=4)
                def add_qualification_to_employee(target=var, choice=selected_qualification):
                    name = choice.get()
                    current = [x.strip() for x in target.get().split(",") if x.strip()]
                    if name and name not in current: current.append(name)
                    target.set(", ".join(current))
                ttk.Button(win, text="Přidat", command=add_qualification_to_employee).grid(row=i, column=3, padx=4, pady=4)
            elif key == "no_night":
                ttk.Entry(win, textvariable=var, width=38).grid(row=i, column=1, sticky="w", padx=8, pady=4)
                def choose_no_night(target=var):
                    selected = [x.strip() for x in target.get().split(",") if x.strip()]
                    CalendarPopup(win, lambda days: target.set(", ".join(days)), selected=selected, multiple=True)
                ttk.Button(win, text="Kalendář", command=choose_no_night).grid(row=i, column=2, padx=4, pady=4)
            elif key == "unavailable":
                ttk.Entry(win, textvariable=var, width=38).grid(row=i, column=1, sticky="w", padx=8, pady=4)
                def choose_unavailable(target=var):
                    current = {}
                    for part in target.get().split(";"):
                        if "=" in part:
                            day_text, reason = part.split("=", 1); current[day_text.strip()] = reason.strip()
                    def picked(day_text):
                        reason = simpledialog.askstring("Důvod nedostupnosti", f"Proč lékař nemůže pracovat dne {day_text}?\nNechte prázdné pro odebrání data.", initialvalue=current.get(day_text, ""), parent=win)
                        if reason is None: return
                        if reason.strip(): current[day_text] = reason.strip()
                        else: current.pop(day_text, None)
                        target.set("; ".join(f"{day}={why}" for day, why in sorted(current.items())))
                    CalendarPopup(win, picked, selected=current)
                ttk.Button(win, text="Kalendář", command=choose_unavailable).grid(row=i, column=2, padx=4, pady=4)
            else:
                ttk.Entry(win, textvariable=var, width=60).grid(row=i, column=1, sticky="ew", padx=8, pady=4)
        win.columnconfigure(1, weight=1)
        def save():
            try:
                name = fields["name"].get().strip()
                if not name: raise ValueError("Jméno nesmí být prázdné.")
                if any(e["name"].casefold() == name.casefold() and (not existing or e["id"] != existing["id"]) for e in self.data["employees"]["items"]):
                    raise ValueError("Každý lékař musí mít jedinečné jméno.")
                def csv(key): return [x.strip() for x in fields[key].get().split(",") if x.strip()]
                quals = csv("qualifications")
                known = {q["name"] for q in self.data["qualifications"]["items"]}
                if any(q not in known for q in quals): raise ValueError("Neznámá kvalifikace. Nejdřív ji přidejte na kartě Kvalifikace.")
                unavailable = {}
                for part in fields["unavailable"].get().split(";"):
                    if part.strip():
                        d, reason = part.split("=", 1); date.fromisoformat(d.strip()); unavailable[d.strip()] = reason.strip()
                no_night = csv("no_night")
                for d in no_night: date.fromisoformat(d)
                minimum = int(fields["min_shifts"].get() or "0")
                maximum = int(fields["max_shifts"].get() or "9999")
                if minimum < 0 or maximum < minimum: raise ValueError("Limity služeb nejsou platné.")
                others = {e["name"]: e["id"] for e in self.data["employees"]["items"] if not existing or e["id"] != existing["id"]}
                relations = {}
                for key in ("cannot_with", "must_with", "can_with"):
                    names = csv(key)
                    if any(n not in others for n in names): raise ValueError(f"{key}: vyberte existující jména jiných lékařů.")
                    relations[key] = [others[n] for n in names]
                emp = {"id": existing["id"] if existing else str(time.time_ns()), "name": name, "qualifications": quals, "no_night": no_night, "unavailable": unavailable, **relations, "min_shifts": minimum, "max_shifts": maximum}
                if existing: self.data["employees"]["items"] = [emp if e["id"] == existing["id"] else e for e in self.data["employees"]["items"]]
                else: self.data["employees"]["items"].append(emp)
                self.persist("employees"); self.refresh_all(); win.destroy()
            except (ValueError, KeyError) as exc: messagebox.showerror("Neplatný vstup", str(exc), parent=win)
        ttk.Button(win, text="Uložit", command=save).grid(row=len(specs), column=1, sticky="e", padx=8, pady=8)

    def remove_employee(self):
        selected = self.emp_tree.selection()
        if not selected: return
        ident = selected[0]
        if not messagebox.askyesno("Odebrání", "Odebrat lékaře a jeho vztahy z konfigurace?"): return
        self.data["employees"]["items"] = [e for e in self.data["employees"]["items"] if e["id"] != ident]
        for e in self.data["employees"]["items"]:
            for relation in ("cannot_with", "must_with", "can_with"):
                e[relation] = [x for x in e.get(relation, []) if x != ident]
        self.persist("employees"); self.refresh_all()

    def get_dates(self):
        first, last = date.fromisoformat(self.start_var.get()), date.fromisoformat(self.end_var.get())
        if last < first:
            raise ValueError("Koncové datum nesmí být před počátečním datem.")
        return [first + timedelta(days=i) for i in range((last-first).days + 1)]

    def generate_requirements(self):
        try: dates = self.get_dates()
        except ValueError as exc: messagebox.showerror("Období", str(exc)); return
        if self.running: messagebox.showwarning("Výpočet běží", "Nejdřív ukončete aktuální výpočet."); return
        self.data["requirements"]["items"] = [{"date": d.isoformat(), "shift": s, "count": 1, "qualifications": []} for d in dates for s in ("denni", "nocni")]
        self.persist("requirements"); self.refresh_all()

    def edit_requirement(self):
        selected = self.req_tree.selection()
        if not selected:
            messagebox.showinfo("Výběr", "Vyberte řádek, který chcete upravit."); return
        idx = int(selected[0]); old = self.data["requirements"]["items"][idx]
        win = tk.Toplevel(self); win.title("Požadavek směny"); win.transient(self); win.grab_set()
        values = {"date": tk.StringVar(value=old["date"]), "shift": tk.StringVar(value=old["shift"]), "count": tk.StringVar(value=str(old["count"]))}
        required = [{"name": required_qualification(q)[0], "count": required_qualification(q)[1]} for q in old.get("qualifications", [])]
        for row, (key, label) in enumerate((("date", "Datum"), ("shift", "denni / nocni"), ("count", "Počet lékařů na směně"))):
            ttk.Label(win, text=label).grid(row=row, column=0, sticky="w", padx=8, pady=4)
            if key == "date":
                ttk.Entry(win, textvariable=values[key], width=30).grid(row=row, column=1, padx=8, pady=4)
                ttk.Button(win, text="Kalendář", command=lambda v=values[key]: CalendarPopup(win, v.set, v.get())).grid(row=row, column=2, padx=4, pady=4)
            else:
                ttk.Entry(win, textvariable=values[key], width=50).grid(row=row, column=1, padx=8, pady=4)

        ttk.Label(win, text="Požadované kvalifikace (počet lékařů s kvalifikací):").grid(row=3, column=0, sticky="nw", padx=8, pady=5)
        qual_tree = ttk.Treeview(win, columns=("name", "count"), show="headings", height=5)
        qual_tree.heading("name", text="Kvalifikace"); qual_tree.heading("count", text="Počet")
        qual_tree.column("name", width=240); qual_tree.column("count", width=90, anchor="center")
        qual_tree.grid(row=3, column=1, columnspan=2, sticky="ew", padx=8, pady=5)

        def refresh_required():
            qual_tree.delete(*qual_tree.get_children())
            for number, item in enumerate(required):
                qual_tree.insert("", "end", iid=str(number), values=(item["name"], item["count"]))

        def qualification_dialog(edit_index=None):
            if not self.data["qualifications"]["items"]:
                messagebox.showinfo("Kvalifikace", "Nejdřív přidejte kvalifikaci na kartě Kvalifikace.", parent=win); return
            child = tk.Toplevel(win); child.title("Požadovaná kvalifikace"); child.transient(win); child.grab_set()
            ttk.Label(child, text="Kvalifikace:").grid(row=0, column=0, padx=8, pady=6, sticky="w")
            choice = tk.StringVar(value=required[edit_index]["name"] if edit_index is not None else "")
            combo = ttk.Combobox(child, textvariable=choice, values=[q["name"] for q in self.data["qualifications"]["items"]], state="readonly", width=28)
            combo.grid(row=0, column=1, padx=8, pady=6)
            ttk.Label(child, text="Počet lékařů:").grid(row=1, column=0, padx=8, pady=6, sticky="w")
            count_var = tk.StringVar(value=str(required[edit_index]["count"] if edit_index is not None else 1))
            ttk.Spinbox(child, from_=1, to=99, textvariable=count_var, width=8).grid(row=1, column=1, padx=8, pady=6, sticky="w")
            def save_qualification():
                try:
                    name = choice.get()
                    count = int(count_var.get())
                    if not name or count < 1: raise ValueError("Vyberte kvalifikaci a zadejte kladný počet.")
                    if any(i != edit_index and item["name"] == name for i, item in enumerate(required)):
                        raise ValueError("Tato kvalifikace už v tabulce je. Upravte její počet.")
                    item = {"name": name, "count": count}
                    if edit_index is None: required.append(item)
                    else: required[edit_index] = item
                    refresh_required(); child.destroy()
                except ValueError as exc: messagebox.showerror("Neplatný údaj", str(exc), parent=child)
            ttk.Button(child, text="Uložit", command=save_qualification).grid(row=2, column=1, padx=8, pady=8, sticky="e")

        buttons = ttk.Frame(win); buttons.grid(row=4, column=1, columnspan=2, sticky="w", padx=8, pady=4)
        ttk.Button(buttons, text="Přidat kvalifikaci", command=lambda: qualification_dialog()).pack(side="left", padx=(0, 4))
        def edit_selected_qualification():
            chosen = qual_tree.selection()
            if chosen: qualification_dialog(int(chosen[0]))
        def remove_selected_qualification():
            chosen = qual_tree.selection()
            if chosen: del required[int(chosen[0])]; refresh_required()
        ttk.Button(buttons, text="Upravit", command=edit_selected_qualification).pack(side="left", padx=4)
        ttk.Button(buttons, text="Odebrat", command=remove_selected_qualification).pack(side="left", padx=4)
        refresh_required()

        def save():
            try:
                date.fromisoformat(values["date"].get()); shift = values["shift"].get().strip().lower(); count = int(values["count"].get())
                known = {q["name"] for q in self.data["qualifications"]["items"]}
                if shift not in ("denni", "nocni") or count < 0 or any(q["name"] not in known or q["count"] < 1 for q in required): raise ValueError("Zkontrolujte směnu, počet lékařů a kvalifikace.")
                self.data["requirements"]["items"][idx] = {"date": values["date"].get(), "shift": shift, "count": count, "qualifications": required}
                self.persist("requirements"); self.refresh_all(); win.destroy()
            except ValueError as exc: messagebox.showerror("Neplatný vstup", str(exc), parent=win)
        ttk.Button(win, text="Uložit směnu", command=save).grid(row=5, column=2, sticky="e", padx=8, pady=8)

    def open_requirement_from_double_click(self, event):
        row = self.req_tree.identify_row(event.y)
        if row:
            self.req_tree.selection_set(row)
            self.edit_requirement()
            return "break"

    def remove_requirement(self):
        selected = self.req_tree.selection()
        if selected:
            del self.data["requirements"]["items"][int(selected[0])]; self.persist("requirements"); self.refresh_all()

    def validate(self):
        dates = self.get_dates()
        employees = self.data["employees"]["items"]
        if not employees: raise ValueError("Přidejte alespoň jednoho lékaře.")
        ids = {e["id"] for e in employees}
        reqs = self.data["requirements"]["items"]
        if not reqs: raise ValueError("Nejsou zadané požadavky na směny.")
        seen = set()
        for r in reqs:
            d = date.fromisoformat(r["date"])
            key = (d, r["shift"])
            if d not in dates or key in seen or r["shift"] not in ("denni", "nocni") or int(r["count"]) < 0:
                raise ValueError("Požadavky obsahují datum mimo období, duplicitu nebo neplatný počet/směnu.")
            seen.add(key)
            known_qualifications = {x["name"] for x in self.data["qualifications"]["items"]}
            for item in r.get("qualifications", []):
                qualification, needed = required_qualification(item)
                if qualification not in known_qualifications or needed < 1:
                    raise ValueError("Požadavek používá neexistující kvalifikaci nebo neplatný počet.")
        if any(x not in ids for e in employees for x in e.get("cannot_with", []) + e.get("must_with", []) + e.get("can_with", [])):
            raise ValueError("Vztah lékařů odkazuje na neexistujícího zaměstnance.")
        return dates

    def start(self):
        if self.running: return
        try:
            dates = self.validate(); mode = self.mode.get(); amount = int(self.amount.get())
            if mode != "ALL" and amount <= 0: raise ValueError("Limit nebo timeout musí být kladný.")
            workers = int(self.workers_var.get())
            if workers < 1: raise ValueError("Počet procesů musí být alespoň 1.")
        except (ValueError, TypeError) as exc: messagebox.showerror("Nelze spustit", str(exc)); return
        self.config_snapshot = json.loads(json.dumps(self.data["employees"]["items"], ensure_ascii=False))
        req_by_shift = {(date.fromisoformat(r["date"]), r["shift"]): (int(r["count"]), r.get("qualifications", [])) for r in self.data["requirements"]["items"]}
        slots = [(d, s, n) for (d, s), (count, _) in sorted(req_by_shift.items()) for n in range(count)]
        if not slots: messagebox.showerror("Nelze spustit", "Požadované počty služeb jsou nulové."); return
        self.requirement_snapshot = [(d, s, q) for (d, s), (_, q) in req_by_shift.items()]
        tasks = make_prefix_tasks(slots, self.config_snapshot, depth=2)
        if not tasks:
            messagebox.showinfo("Výsledek", "Podle základní dostupnosti nelze obsadit ani začátek rozpisu.")
            self.solutions = 0
            self.result_paths = []
            self.export_button.config(state="disabled")
            self.results_note.set("Pro aktuální požadavky nebyla nalezena žádná možná úvodní kombinace.")
            for item in self.result_tree.get_children(): self.result_tree.delete(item)
            self.set_status("Nebylo nalezeno žádné řešení")
            log_line("Hledání ukončeno před spuštěním procesů: žádná přípustná úvodní kombinace.")
            return
        random.shuffle(tasks)
        worker_count = min(workers, len(tasks))
        run_dir = BASE / "vysledky" / f"beh_{time.strftime('%Y%m%d_%H%M%S')}_{time.time_ns()}"
        try:
            run_dir.mkdir(parents=True, exist_ok=False)
            metadata = {
                "schema_version": 1,
                "mode": mode,
                "period_from": dates[0].isoformat(),
                "period_to": dates[-1].isoformat(),
                "employees": [{"id": e["id"], "name": e["name"]} for e in self.config_snapshot],
            }
            (run_dir / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            messagebox.showerror("Výsledky", f"Nelze vytvořit složku pro výsledky: {exc}")
            return
        self.mode_snapshot, self.amount_snapshot = mode, amount
        self.stop_event, self.pause_event = self.ctx.Event(), self.ctx.Event()
        self.limit_counter = self.ctx.Value("q", 0)
        self.output = self.ctx.Queue(maxsize=128)
        self.task_queue = self.ctx.Queue()
        for task in tasks: self.task_queue.put(task)
        for _ in range(worker_count): self.task_queue.put(None)
        self.processes = []
        self.done_workers = set()
        self.worker_status = {}
        self.stop_reason = None
        self.stop_requested_at = None
        self.worker_found = {worker_id: 0 for worker_id in range(worker_count)}
        self.result_paths = [run_dir / f"proces_{worker_id:03d}.jsonl" for worker_id in range(worker_count)]
        for worker_id, result_path in enumerate(self.result_paths):
            proc = self.ctx.Process(target=worker, args=(worker_id, self.task_queue, slots, self.config_snapshot, self.requirement_snapshot, mode, amount, self.limit_counter, self.stop_event, self.pause_event, self.output, str(result_path)))
            self.processes.append(proc)
        self.running = True; self.solutions = 0
        for item in self.result_tree.get_children(): self.result_tree.delete(item)
        self.results_note.set(f"Ukázková řešení jsou v tabulce. Úplné výsledky se ukládají do {run_dir}.")
        log_line(f"Spuštěn výpočet režim={mode}, procesů={len(self.processes)}, úloh={len(tasks)}, období={dates[0]} až {dates[-1]}.")
        self.pause_btn.config(state="normal"); self.start_btn.config(state="disabled")
        self.export_button.config(state="disabled")
        self.set_status("Výpočet běží")
        self.started_at = time.monotonic()
        self.next_log_refresh = self.started_at + 1
        self.launching = True
        self.launch_thread = threading.Thread(target=self.launch_workers, daemon=True)
        self.launch_thread.start()
        self.after(50, self.poll)

    def launch_workers(self):
        for worker_id, process in enumerate(self.processes):
            if self.stop_event.is_set(): break
            try:
                process.start()
            except Exception as exc:
                self.stop_reason = "Nepodařilo se spustit pracovní proces"
                log_line(f"CHYBA při spouštění procesu {worker_id}: {exc}")
                self.stop_event.set()
                break
        self.launching = False

    def pause(self):
        if self.running:
            self.pause_event.set(); self.pause_btn.config(state="disabled"); self.resume_btn.config(state="normal")
            self.set_status("Pozastaveno"); log_line("Výpočet pozastaven uživatelem."); self.refresh_log()

    def resume(self):
        if self.running:
            self.pause_event.clear(); self.pause_btn.config(state="normal"); self.resume_btn.config(state="disabled")
            self.set_status("Výpočet pokračuje"); log_line("Výpočet obnoven."); self.refresh_log()

    def cancel(self):
        if self.running:
            self.stop_reason = "Ukončeno uživatelem"
            self.stop_event.set(); self.pause_event.clear()
            self.stop_requested_at = time.monotonic()
            self.set_status("Ukončuji výpočet"); log_line("Uživatel požádal o ukončení výpočtu."); self.refresh_log()

    def restart(self):
        if self.running: self.cancel(); self.after(200, self.restart_when_stopped)
        else: self.start()

    def restart_when_stopped(self):
        if self.running: self.after(100, self.restart_when_stopped)
        else: self.start()

    def poll(self):
        if not self.running: return
        if self.mode_snapshot == "TIMEOUT" and time.monotonic() - self.started_at >= self.amount_snapshot and not self.stop_event.is_set():
            self.stop_reason = "Časový limit dosažen"
            self.stop_event.set(); self.pause_event.clear(); self.set_status(self.stop_reason)
            self.stop_requested_at = time.monotonic()
            log_line(f"Dosažen timeout {self.amount_snapshot} sekund.")

        # Omezíme práci v jedné smyčce GUI. Fronta je také omezená, takže
        # rychlé procesy nemohou zaplnit paměť ani zablokovat překreslování.
        messages = 0
        while messages < 40:
            try:
                msg = self.output.get_nowait()
            except queue.Empty:
                break
            messages += 1
            if msg[0] == "sample":
                self.display_solution(msg[3], f"Vzorek {msg[1] + 1}.{msg[2]}")
            elif msg[0] == "progress":
                self.worker_status[msg[1]] = f"listy {msg[2]}, řešení {msg[3]}"
                self.worker_found[msg[1]] = msg[3]
            elif msg[0] == "done":
                self.done_workers.add(msg[1])
                self.worker_found[msg[1]] = msg[3]
                log_line(f"Proces {msg[1]} skončil; listů={msg[2]}, řešení={msg[3]}.")

        if self.mode_snapshot == "LIMIT":
            self.solutions = self.limit_counter.value
        else:
            self.solutions = sum(self.worker_found.values())
        alive = any(proc.is_alive() for proc in self.processes)
        crashed = [(i, proc.exitcode) for i, proc in enumerate(self.processes) if proc.exitcode not in (0, None)]
        if crashed and not self.stop_event.is_set():
            for worker_id, exitcode in crashed:
                log_line(f"CHYBA: proces {worker_id} skončil s kódem {exitcode}.")
            self.stop_reason = "Výpočet přerušen kvůli chybě procesu"
            self.stop_event.set()
            self.stop_requested_at = time.monotonic()
        if self.stop_event.is_set():
            if self.stop_reason is None and self.mode_snapshot == "LIMIT" and self.limit_counter.value >= self.amount_snapshot:
                self.stop_reason = f"Dosažen limit {self.amount_snapshot} řešení"
            self.set_status(self.stop_reason or "Ukončuji výpočet")
            if self.stop_requested_at is None: self.stop_requested_at = time.monotonic()
            if alive and time.monotonic() - self.stop_requested_at > 2:
                for proc in self.processes:
                    if proc.is_alive(): proc.terminate()
        if not alive and not self.launching and (self.stop_event.is_set() or len(self.done_workers) == len(self.processes)):
            self.running = False; self.start_btn.config(state="normal"); self.pause_btn.config(state="disabled"); self.resume_btn.config(state="disabled")
            self.export_button.config(state="normal")
            reason = self.stop_reason or "Výpočet dokončen"
            self.set_status(reason)
            log_line(f"Výpočet ukončen ({reason}), nalezeno {self.solutions} řešení.")
            self.results_note.set(f"Všechny výsledky jsou uložené v {self.result_paths[0].parent}. Tabulka zobrazuje vzorek.")
            self.refresh_log()
            for proc in self.processes:
                if proc.pid is not None: proc.join(timeout=0)
            self.task_queue.cancel_join_thread()
            self.output.close()
            self.task_queue.close()
            return
        self.set_status(self.run_state)
        if time.monotonic() >= self.next_log_refresh:
            self.refresh_log()
            self.next_log_refresh = time.monotonic() + 1
        self.after(50, self.poll)

    def display_solution(self, chosen, label):
        names = {e["id"]: e["name"] for e in self.config_snapshot}
        grouped = {}
        for d, shift, ident in chosen: grouped.setdefault((d, shift), []).append(names[ident])
        for (d, shift), people in sorted(grouped.items()): self.result_tree.insert("", "end", values=(label, d.isoformat(), shift, ", ".join(people)))
        self.set_status(self.run_state)

    def set_status(self, state=None):
        if state is not None:
            self.run_state = state
        active = sum(process.is_alive() for process in self.processes)
        self.status.set(f"{self.run_state} | řešení: {self.solutions} | aktivní procesy: {active}")

    def export_csv(self):
        paths = [result_path for result_path in getattr(self, "result_paths", []) if result_path.exists()]
        if not any(path.exists() and path.stat().st_size for path in paths):
            messagebox.showinfo("Export", "Zatím není co exportovat."); return
        path = filedialog.asksaveasfilename(title="Uložit rozpisy", defaultextension=".csv", filetypes=(("CSV", "*.csv"), ("Všechny soubory", "*.*")))
        if path:
            names = {e["id"]: e["name"] for e in self.config_snapshot}
            rows = 0
            with open(path, "w", newline="", encoding="utf-8-sig") as file:
                writer = csv.writer(file, delimiter=";")
                writer.writerow(("řešení", "datum", "směna", "lékaři"))
                for result_path in paths:
                    with result_path.open("r", encoding="utf-8") as results:
                        for line in results:
                            try:
                                result = json.loads(line)
                            except json.JSONDecodeError:
                                continue
                            grouped = {}
                            for day, shift, ident in result["assignments"]:
                                grouped.setdefault((day, shift), []).append(names.get(ident, ident))
                            label = f"{result['worker'] + 1}.{result['number']}"
                            for (day, shift), people in sorted(grouped.items()):
                                writer.writerow((label, day, shift, ", ".join(people)))
                                rows += 1
            log_line(f"Výsledky exportovány do CSV: {path}.")
            messagebox.showinfo("Export", f"Uloženo {rows} řádků se službami ze všech nalezených rozpisů.")

    def acquire_lock(self):
        self.lock_file = open(BASE / ".planner.lock", "a+b")
        self.lock_file.seek(0, os.SEEK_END)
        if self.lock_file.tell() == 0:
            self.lock_file.write(b"0"); self.lock_file.flush()
        self.lock_file.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(self.lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def close(self):
        if self.running:
            self.stop_event.set(); self.pause_event.clear()
            if getattr(self, "launch_thread", None) and self.launch_thread.is_alive():
                self.launch_thread.join(timeout=2)
            for proc in self.processes:
                if proc.pid is not None and proc.is_alive(): proc.terminate()
                if proc.pid is not None: proc.join(timeout=1)
        if self.lock_file:
            self.lock_file.close()
        for name in ("output", "task_queue"):
            channel = getattr(self, name, None)
            if channel is not None:
                channel.cancel_join_thread()
                channel.close()
        self.destroy()


if __name__ == "__main__":
    mp.freeze_support()
    App().mainloop()
