"""Маршрутизация по метаданным, заданным приложением."""
import argparse


def choose_backend(*, personal_data=False, confidentiality="public", complexity="routine"):
    if confidentiality not in {"public", "internal", "restricted"} or complexity not in {"routine", "complex"}:
        raise ValueError("Неподдерживаемые метаданные.")
    if type(personal_data) is not bool:
        raise ValueError("Признак персональных данных должен быть логическим.")
    if personal_data or confidentiality != "public":
        return "local"
    return "cloud" if complexity == "complex" else "local"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--personal-data", action="store_true")
    parser.add_argument("--confidentiality", choices=("public", "internal", "restricted"), default="public")
    parser.add_argument("--complexity", choices=("routine", "complex"), default="routine")
    args = parser.parse_args()
    print(choose_backend(personal_data=args.personal_data,
                         confidentiality=args.confidentiality, complexity=args.complexity))
