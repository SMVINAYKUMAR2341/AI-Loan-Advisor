"""Product definitions shared by submission, review and the portal."""

import json
import os
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# Numeric fields start with #. Monetary values are INR.
PRODUCTS = {
    "PERSONAL": ("Expense category|#Budget|#Savings|#Other contributions", "Expense estimate"),
    "WEDDING": ("Event date|#Budget|#Savings|#Other contributions", "Quotation"),
    "HOME": (
        "Property address|Property type|Seller|Construction status|#Price|#Down payment",
        "Sale agreement, title and property records",
    ),
    "VEHICLE": ("Make and model|New or used|Dealer|#On-road price|#Down payment", "Dealer quotation"),
    "MEDICAL": (
        "Hospital|#Treatment estimate|#Confirmed cover|#Assistance",
        "Cost estimate without clinical records",
    ),
    "EDUCATION": (
        "Student|Institution|Course|#Course months|#Fees|#Living costs|#Scholarship|#Moratorium months",
        "Admission and fees",
    ),
    "VENTURE": (
        "Business name|Registration|Business type|#Years trading|#Turnover|#Net income|#Liabilities|Use of funds|#Project cost",
        "Registration, statements and tax records",
    ),
    "HOMEIMPROVEMENT": (
        "Address|Ownership|Work planned|Contractor|#Budget|#Contribution",
        "Property records and contractor quote",
    ),
    "DEBTCONSOLIDATION": ("#Cash contribution", "Creditor payoff statements"),
}
ROLES = Literal["individual", "co-applicant", "guarantor"]
ASSETS = Literal[
    "Residential property", "Commercial property", "Land", "Vehicle", "Gold", "Silver", "Fixed deposit", "Other"
]


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = "demo-1"
    collateral: bool = False
    guarantor: bool = False
    max_ltv: float = Field(75, gt=0, le=100)
    max_foir: float = Field(60, gt=0, le=100)


def policy(product):
    overrides = json.loads(os.getenv("LOAN_PRODUCT_POLICIES", "{}"))
    return Policy.model_validate(
        {"collateral": product in {"HOME", "VEHICLE"}, **overrides.get(product, {})}
    )


class Debt(BaseModel):
    lender: str = Field(min_length=1, max_length=120)
    balance: float = Field(gt=0, le=1e12)
    emi: float = Field(gt=0, le=1e12)


class Intake(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    details: dict[str, str] = Field(default_factory=dict, max_length=15)
    debts: list[Debt] = Field(default_factory=list, max_length=25)
    role: ROLES = "individual"
    spouse: bool = False
    secured: bool = False

    def check(self, product, married, amount=None, debt=None):
        if self.spouse and (not married or self.role == "individual"):
            raise ValueError("Select a role for your spouse only when married")
        fields = PRODUCTS[product][0].split("|")
        if set(self.details) != set(fields):
            raise ValueError("Complete the purpose details")
        for key, value in self.details.items():
            if not value or len(value) > 300 or (key.startswith("#") and not 0 <= float(value) <= 1e12):
                raise ValueError("Invalid " + key)
        if bool(self.debts) != (product == "DEBTCONSOLIDATION"):
            raise ValueError("List each debt only for debt consolidation")
        values = [float(self.details[k]) for k in fields if k.startswith("#")]
        if product == "DEBTCONSOLIDATION":
            needed = sum(x.balance for x in self.debts) - values[0]
            if debt is not None and sum(x.emi for x in self.debts) > debt + 0.01:
                raise ValueError("Include all listed EMIs in monthly debt payments")
        elif product == "EDUCATION":
            months, fees, living, scholarship, grace = values
            if not 1 <= months <= 360 or not months.is_integer() or not grace.is_integer() or grace > 360:
                raise ValueError("Check course and moratorium months")
            needed = fees + living - scholarship
        elif product == "VENTURE":
            needed = values[-1]
        else:
            needed = values[0] - sum(values[1:])
        if needed <= 0 or (amount is not None and amount > needed + 0.01):
            raise ValueError("Requested amount exceeds the remaining funding need")
        return self
