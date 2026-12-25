"""Write two small made-up CMS files with the real header and the quirks the pipeline has to survive.

    python tests/cms_sample.py OUT_DIR

No real provider appears: NPIs start with 9, and real ones start with 1 or 2.
"""
import csv
import random
import sys
from pathlib import Path

HEADER = """Rndrng_NPI,Rndrng_Prvdr_Last_Org_Name,Rndrng_Prvdr_First_Name,Rndrng_Prvdr_MI,Rndrng_Prvdr_Crdntls,Rndrng_Prvdr_Ent_Cd,
Rndrng_Prvdr_St1,Rndrng_Prvdr_St2,Rndrng_Prvdr_City,Rndrng_Prvdr_State_Abrvtn,Rndrng_Prvdr_State_FIPS,Rndrng_Prvdr_Zip5,Rndrng_Prvdr_RUCA,
Rndrng_Prvdr_RUCA_Desc,Rndrng_Prvdr_Cntry,Rndrng_Prvdr_Type,Rndrng_Prvdr_Mdcr_Prtcptg_Ind,HCPCS_Cd,HCPCS_Desc,HCPCS_Drug_Ind,Place_Of_Srvc,
Tot_Benes,Tot_Srvcs,Tot_Bene_Day_Srvcs,Avg_Sbmtd_Chrg,Avg_Mdcr_Alowd_Amt,Avg_Mdcr_Pymt_Amt,Avg_Mdcr_Stdzd_Amt""".replace("\n", "").split(",")
STATES = [("MA", "25"), ("CA", "06"), ("TX", "48"), ("DC", "11"), ("AK", "02"), ("PR", "72"), ("AS", "60"), ("AE", "9B"), ("XX", "99")]
CODES = [("99213", "Office visit, 20-29 minutes", "N"), ("99214", "Office visit, 30-39 minutes", "N"), ("J0585", 'Injection, "onabotulinumtoxina", 1 unit', "Y"),
         ("A0425", "Ground mileage, per statute mile", "N"), ("66984", "Removal of cataract with insertion of lens", "N")]
SPECIALTIES = ["Internal Medicine", "Nurse Practitioner", "Cardiology", "Ambulance Service Provider"]


def write(folder, providers=300, seed=7):
    """-> (path of the 2023 file, path of the 2024 file)"""
    paths = []
    for year in (2023, 2024):
        rng = random.Random(seed + year)
        rows = []
        for i in range(providers + (year == 2024) * 20):
            org = i % 10 == 0
            state, fips = STATES[i % len(STATES)]
            who = [str(9_000_000_000 + i), f"Sample {i}", "" if org else "Pat", "", "" if org else rng.choice(["M.D.", "NP", "PA-C", " "]), "O" if org else "I",
                   "1 Main St, Suite 2", "", "Town", state, fips, "00000", rng.choice(["1", "1.1", "4", "7.2", "10", "99", ""]), "", "CA" if i % 50 == 49 else "US",
                   SPECIALTIES[i % len(SPECIALTIES)]]
            for code, what, drug in rng.sample(CODES, 3):
                for place in rng.sample("FO", rng.choice([1, 1, 2])):
                    services = rng.randint(11, 900) + (rng.randint(1, 9) / 10 if code in ("A0425", "J0585") else 0)
                    paid = rng.uniform(5, 150)
                    rows.append([*who, "N" if i % 40 == 0 and place == "O" else "Y", code, what, drug, place, rng.randint(11, 200), services,
                                 int(services), round(paid * 3.1, 9), round(paid * 1.25, 9), round(paid, 9), round(paid * rng.uniform(.9, 1.1), 9)])
        paths.append(str(Path(folder) / f"cms_{year}.csv"))
        with open(paths[-1], "w", newline="") as f:
            csv.writer(f).writerows([HEADER, *rows])
    return paths


if __name__ == "__main__":
    Path(sys.argv[1]).mkdir(parents=True, exist_ok=True)
    print(*write(sys.argv[1]))
