"""Seeds demo data for manual acceptance (P-01 / basic flows).

Run: python demo_seed.py
"""
from service import init, import_orders_csv, rebuild_plan, create_case
from db import connect

def main():
    init()
    conn = connect()
    try:
        # clean demo orders/cases for repeatable demo (only if no history conflicts desired)
        # We'll only insert if missing.
        pass
    finally:
        conn.close()

    # Seed 3 orders for P-01 style demo in shift S1
    csv_text = "code;model;minutes\nP1;Корпус;30\nP2;Крышка;20\nP3;Крепление;15\n"
    res = import_orders_csv("S1", csv_text, actor="Начальник смены", filename="demo_seed.csv", command_id="demo-seed-import-1")
    print("import:", res)
    plan = rebuild_plan("S1", actor="Лаборант", version="v1", command_id="demo-seed-plan-1", reason="demo seed")
    print("plan:", plan)

    # Seed a case from A for B2 review
    case = create_case(command_id="demo-seed-case-1", case_id="CASE-DEMO-001", kind="print_request", author="Автор модели",
                       payload={"model": "Корпус", "copies": 3, "minutes_per_copy": 18, "promised_minute": 75, "shift_code": "S1"})
    print("case:", case)

if __name__ == "__main__":
    main()
