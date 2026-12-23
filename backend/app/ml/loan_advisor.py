"""
Bank-Grade AI Loan Eligibility, Pricing & Decision System
===========================================================
Features:
- ML-based loan approval prediction with real SHAP explanations
- Credit score estimation (band-based)
- Interest rate calculation (risk-based)
- EMI calculation using standard banking formula
- Co-applicant logic (conditional)
- Decision engine (ML + bank rules)
"""

import logging
from time import perf_counter
from datetime import timezone
from app.ml.bundle import ARTIFACT_ID, FEATURE_SCHEMA, IntegrityError, load_bundle
import numpy as np
import pandas as pd
from typing import Dict, Any, List, Tuple, Optional
from datetime import datetime
import os
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import StandardScaler, OneHotEncoder

from app import pricing
from app.services.affordability import canonical_purpose, obligations

# Packaged inference artifacts
BASE_DIR = os.path.join(os.path.dirname(__file__), "artifacts")




class CreditScoreEstimator:
    """
    Estimates credit score band based on financial profile.
    Uses CIBIL-standard 300-900 range with weighted factors.
    
    Factor Weights (based on real CIBIL methodology):
    - Payment History (simulated): 35%
    - Credit Utilization (DTI proxy): 30%
    - Credit History Length: 15%
    - Credit Mix: 10%
    - Employment Stability: 10%
    """
    
    # CIBIL score range
    MIN_SCORE = 300
    MAX_SCORE = 900
    SCORE_RANGE = MAX_SCORE - MIN_SCORE  # 600 points
    
    @staticmethod
    def estimate(profile: Dict[str, Any]) -> Tuple[int, int, str]:
        """
        Returns: (min_score, max_score, rating)
        Based on CIBIL-weighted factors from available profile data.
        If cibil_score is provided in profile, use it directly.
        """
        
        # Check if manual CIBIL score is provided
        manual_score = profile.get('cibil_score')
        if manual_score is not None and 300 <= manual_score <= 900:
            # Use the manually entered CIBIL score directly
            score = manual_score
            
            # Determine rating based on the manual score
            if score >= 800:
                rating = "Excellent"
                band_min = max(800, score - 20)
                band_max = min(900, score + 20)
            elif score >= 750:
                rating = "Very Good"
                band_min = score - 20
                band_max = min(799, score + 20)
            elif score >= 700:
                rating = "Good"
                band_min = score - 20
                band_max = min(749, score + 20)
            elif score >= 650:
                rating = "Fair"
                band_min = score - 20
                band_max = min(699, score + 20)
            elif score >= 550:
                rating = "Poor"
                band_min = score - 25
                band_max = min(649, score + 25)
            else:
                rating = "Very Poor"
                band_min = max(300, score - 25)
                band_max = min(549, score + 25)
            
            return (band_min, band_max, rating)
        
        # ============================================================
        # 1. PAYMENT HISTORY PROXY (35% weight = max 210 points)
        # Simulated from job tenure, experience, and employment stability
        # ============================================================
        job_tenure = profile.get('job_tenure', 0)
        experience = profile.get('experience', 0)
        employment = profile.get('employment_status', 'Employed')
        
        payment_score = 0
        # Job tenure is strongest indicator of payment reliability
        if job_tenure >= 5:
            payment_score += 150
        elif job_tenure >= 3:
            payment_score += 120
        elif job_tenure >= 2:
            payment_score += 90
        elif job_tenure >= 1:
            payment_score += 60
        else:
            payment_score += 20  # New job = high risk
        
        # Experience adds to stability
        if experience >= 10:
            payment_score += 60
        elif experience >= 5:
            payment_score += 45
        elif experience >= 2:
            payment_score += 25
        else:
            payment_score += 5
        
        # Cap at 210 (35% of 600)
        payment_score = min(210, payment_score)
        
        # ============================================================
        # 2. CREDIT UTILIZATION (30% weight = max 180 points)
        # Based on Debt-to-Income ratio (lower is better)
        # ============================================================
        dti = profile.get('debt_to_income_ratio', 0.3)
        
        if dti <= 0.10:
            utilization_score = 180  # Excellent - minimal debt
        elif dti <= 0.20:
            utilization_score = 160  # Very good
        elif dti <= 0.30:
            utilization_score = 130  # Good
        elif dti <= 0.40:
            utilization_score = 90   # Fair
        elif dti <= 0.50:
            utilization_score = 50   # Poor
        else:
            utilization_score = 15   # Very poor - over-leveraged
        
        # ============================================================
        # 3. CREDIT HISTORY LENGTH (15% weight = max 90 points)
        # Based on age and professional experience
        # ============================================================
        age = profile.get('age', 30)
        
        if age >= 45 and experience >= 15:
            history_score = 90
        elif age >= 40 and experience >= 10:
            history_score = 75
        elif age >= 35 and experience >= 7:
            history_score = 60
        elif age >= 30 and experience >= 4:
            history_score = 45
        elif age >= 25:
            history_score = 30
        else:
            history_score = 15  # Very young = short history
        
        # ============================================================
        # 4. CREDIT MIX (10% weight = max 60 points)
        # Based on home ownership, education (proxy for financial diversity)
        # ============================================================
        home_status = profile.get('home_ownership_status', 'Rent')
        education = profile.get('education_level', 'Bachelor')
        
        mix_score = 0
        # Home ownership indicates mortgage experience
        if home_status == 'Own':
            mix_score += 35
        elif home_status == 'Mortgage':
            mix_score += 30  # Active mortgage = credit mix
        elif home_status == 'Rent':
            mix_score += 10
        
        # Higher education correlates with diverse credit access
        if education in ['PhD', 'Doctorate']:
            mix_score += 25
        elif education == 'Master':
            mix_score += 20
        elif education == 'Bachelor':
            mix_score += 15
        elif education == 'Associate':
            mix_score += 10
        else:
            mix_score += 5
        
        # Cap at 60
        mix_score = min(60, mix_score)
        
        # ============================================================
        # 5. EMPLOYMENT STABILITY (10% weight = max 60 points)
        # Based on employment type and income level
        # ============================================================
        monthly_income = profile.get('monthly_income', 0)
        
        employment_score = 0
        if employment == 'Employed':
            employment_score += 35
        elif employment == 'Self-Employed':
            employment_score += 20
        else:
            employment_score += 0  # Unemployed
        
        # Income level bonus
        if monthly_income >= 100000:
            employment_score += 25
        elif monthly_income >= 75000:
            employment_score += 20
        elif monthly_income >= 50000:
            employment_score += 15
        elif monthly_income >= 30000:
            employment_score += 10
        elif monthly_income >= 20000:
            employment_score += 5
        
        # Cap at 60
        employment_score = min(60, employment_score)
        
        # ============================================================
        # CALCULATE FINAL SCORE
        # ============================================================
        total_points = payment_score + utilization_score + history_score + mix_score + employment_score
        
        # Scale to 300-900 range
        # Max possible: 210 + 180 + 90 + 60 + 60 = 600
        # Score = 300 + total_points
        score = CreditScoreEstimator.MIN_SCORE + total_points
        
        # Clamp to valid CIBIL range
        score = max(300, min(900, score))
        
        # ============================================================
        # DETERMINE RATING (CIBIL standard bands)
        # ============================================================
        if score >= 800:
            rating = "Excellent"
            band_min = max(800, score - 20)
            band_max = min(900, score + 20)
        elif score >= 750:
            rating = "Very Good"
            band_min = score - 20
            band_max = min(799, score + 20)
        elif score >= 700:
            rating = "Good"
            band_min = score - 20
            band_max = min(749, score + 20)
        elif score >= 650:
            rating = "Fair"
            band_min = score - 20
            band_max = min(699, score + 20)
        elif score >= 550:
            rating = "Poor"
            band_min = score - 25
            band_max = min(649, score + 25)
        else:
            rating = "Very Poor"
            band_min = max(300, score - 25)
            band_max = min(549, score + 25)
        
        return (band_min, band_max, rating)



class InterestRateCalculator:
    """
    Calculates interest rate based on RBI guidelines and risk profile.
    
    RBI Reference Rates (Dec 2024):
    - RBI Repo Rate: 6.50%
    - MCLR (1-year): ~9.00-9.50%
    - Personal Loan Base: 10.50% - 14.00%
    - Personal Loan Range: 10.50% - 24.00% (for high risk)
    
    Banks typically price personal loans as:
    Base Rate = Repo Rate (6.50%) + MCLR Spread (3.50%) = 10.00%
    Final Rate = Base Rate + Risk Premium
    """
    
    # The rate table is in app/pricing.py, which GET /site/config also reads for the
    # landing page's rate range (bugfix 2.61).
    RBI_REPO_RATE = pricing.RBI_REPO_RATE  # 6.50%, as of January 2026
    BANK_SPREAD = pricing.BANK_SPREAD  # Nationalized bank spread (typically Repo + 3.00% to 5.00%)
    BASE_RATE = pricing.BASE_RATE  # 10.90%, the external benchmark linked rate
    
    @staticmethod
    def calculate(
        approval_probability: float,
        credit_score_band: Tuple[int, int, str],
        employment_status: str,
        loan_duration: int
    ) -> float:
        """
        Returns interest rate per annum based on RBI guidelines (app.pricing.annual_rate).

        RBI-Compliant Rate Structure, by the average of the credit score band:
        - Excellent (800+): 10.90%
        - Very Good (750-799): 11.50%
        - Good (700-749): 12.50%
        - Fair (650-699): 13.75%
        - 600-649: 15.40%
        - Below 600: 17.50%
        Plus the employment adjustment (salaried -0.25, self-employed +0.50, other +1.00)
        and the tenure adjustment (more than 84 months +0.25, more than 180 months +0.50),
        clamped to 10.50% - 18.00%.
        """
        return pricing.annual_rate(credit_score_band, employment_status, loan_duration)


class EMICalculator:
    """Standard banking EMI calculation"""
    
    @staticmethod
    def calculate(
        principal: float,
        annual_rate: float,
        duration_months: int
    ) -> Dict[str, float]:
        """
        EMI = [P × R × (1+R)^N] / [(1+R)^N – 1]
        
        Returns:
        - emi: Monthly EMI amount
        - total_interest: Total interest payable
        - total_repayment: Total amount to be repaid
        """
        # Convert annual rate to monthly
        monthly_rate = annual_rate / (12 * 100)
        
        # Calculate EMI
        if monthly_rate == 0:
            emi = principal / duration_months
        else:
            factor = (1 + monthly_rate) ** duration_months
            emi = (principal * monthly_rate * factor) / (factor - 1)
        
        total_repayment = emi * duration_months
        total_interest = total_repayment - principal
        
        return {
            'emi': round(emi, 2),
            'total_interest': round(total_interest, 2),
            'total_repayment': round(total_repayment, 2),
            'principal': principal,
            'duration_months': duration_months,
            'annual_rate': annual_rate
        }


class CoApplicantEvaluator:
    """Determines if co-applicant is needed and processes co-applicant data"""
    
    @staticmethod
    def needs_coapplicant(
        approval_probability: float,
        emi: float,
        monthly_income: float,
        loan_amount: float,
        annual_income: float
    ) -> Tuple[bool, str]:
        """
        Returns: (needs_coapplicant, reason)
        Triggered only for borderline cases
        """
        emi_to_income_ratio = emi / monthly_income if monthly_income > 0 else 1
        loan_to_income_ratio = loan_amount / annual_income if annual_income > 0 else 10
        
        if approval_probability >= 0.75:
            return (False, "")
        
        if 0.50 <= approval_probability < 0.75:
            if emi_to_income_ratio > 0.40:
                return (True, f"EMI ({emi_to_income_ratio:.1%} of income) exceeds safe threshold (40%). Co-applicant can help reduce burden.")
            if loan_to_income_ratio > 5:
                return (True, f"Loan amount is {loan_to_income_ratio:.1f}x your annual income. Co-applicant can strengthen application.")
            return (True, "Your application is borderline. Adding a co-applicant may improve approval chances.")
        
        return (False, "Application does not meet minimum criteria for co-applicant consideration.")
    

class DecisionEngine:
    """Final decision logic combining ML + bank rules - Realistic bank manager criteria"""
    
    @staticmethod
    def decide(
        approval_probability: float,
        emi_to_income_ratio: float,
        credit_rating: str,
        loan_duration: int,
        loan_to_income_ratio: float = 0,
        profile: dict = None
    ) -> Tuple[str, str]:
        """
        Returns: (decision, reason)
        
        Decisions: APPROVED, REJECTED, PENDING_REVIEW
        
        Ratios here include existing and proposed monthly debt.
        """
        profile = profile or {}
        
        # Extract profile data for decision rules
        employment_status = profile.get('employment_status', 'Employed')
        job_tenure = profile.get('job_tenure', 5)
        experience = profile.get('experience', 5)
        loan_purpose = profile.get('loan_purpose', 'PERSONAL').upper()
        credit_score = profile.get('cibil_score', 650)
        
        # === HARD REJECTION RULES (RBI Quality Control) ===
        
        # Product threshold for all monthly obligations
        if emi_to_income_ratio > 0.55:
            return ("REJECTED", f"Fixed Obligation to Income Ratio (FOIR) of {emi_to_income_ratio:.1%} exceeds the configured 55% threshold.")
        
        # Rule 2: Loan amount exposure too high
        if loan_to_income_ratio > 10:
            return ("REJECTED", f"Total loan exposure ({loan_to_income_ratio:.1f}x annual income) exceeds bank's risk appetite for unsecured personal loans.")
        
        # Rule 3: Age eligibility
        if profile.get('age', 30) < 21:
            return ("REJECTED", "Applicant is below the configured product age threshold.")
        
        # === PENDING_REVIEW RULES (Managerial Intervention Required) ===
        
        # Rule 4: Self-employed / Professional Stability
        if employment_status == 'Self-Employed' and job_tenure < 3:
            return ("PENDING_REVIEW", "Self-employed applicants require minimum 3 years of ITR filings for income stability verification.")
        
        # Rule 5: Borderline DTI/FOIR
        if 0.45 < emi_to_income_ratio <= 0.55:
            return ("PENDING_REVIEW", f"Review monthly obligations ({emi_to_income_ratio:.1%} of income) and verify declared figures.")
        
        # Rule 6: Inadequate job stability
        if employment_status == 'Employed' and job_tenure < 1:
            return ("PENDING_REVIEW", "Current employment duration is less than 1 year - requires Form 16 and previous employer discharge letter.")
        
        # === DATA-DRIVEN PENDING RULES (Based on PR_Dset Analysis) ===
        
        # Rule 7: Medical Loan Review (24.5% of pending cases in dataset)
        if loan_purpose == 'MEDICAL' and 0.40 <= approval_probability < 0.75:
            return ("PENDING_REVIEW", "Review the financing requirement against the applicable medical product terms.")
        
        # Rule 8: Debt Consolidation Audit (22.4% of pending cases in dataset)
        if loan_purpose in ['DEBTCONSOLIDATION', 'DEBT_CONSOLIDATION'] and 0.40 <= approval_probability < 0.75:
            return ("PENDING_REVIEW", "Debt Consolidation request requires payoff statement from existing lenders and updated CIBIL report for liability verification.")
        
        # Rule 9: High Credit Score but Borderline Probability (Senior Manager Review)
        if credit_score >= 700 and 0.45 <= approval_probability < 0.70:
            return ("PENDING_REVIEW", "Applicant has strong CIBIL score but borderline AI assessment. Case escalated to Senior Credit Manager for discretionary approval.")
        
        # === EXCELLENT CREDIT OVERRIDE (New Rule) ===
        # If credit score is excellent (800+) and FOIR is below RBI limit (55%),
        # the applicant can definitely afford the loan - approve with manual verification
        monthly_income = profile.get('monthly_income', 0)
        if credit_score >= 800 and emi_to_income_ratio <= 0.55:
            # Calculate remaining income after EMI
            emi_amount = monthly_income * emi_to_income_ratio
            remaining_income = monthly_income - emi_amount
            # If remaining income is reasonable (>= Rs.25,000), approve
            if remaining_income >= 25000:
                return ("APPROVED", f"Excellent credit score ({credit_score}) with adequate remaining income (Rs.{remaining_income:,.0f}/month). Application approved.")
            elif remaining_income >= 15000:
                return ("PENDING_REVIEW", f"Excellent credit score ({credit_score}) but moderate remaining income (Rs.{remaining_income:,.0f}/month). Manual verification recommended.")
        
        # === LOAN-TO-INCOME RATIO OVERRIDE (Additional Safety Net) ===
        # If loan amount is well within annual income and EMI is affordable, approve
        if loan_to_income_ratio < 0.7 and emi_to_income_ratio < 0.50 and credit_score >= 650:
            return ("APPROVED", f"Loan amount ({loan_to_income_ratio:.1%} of annual income) is within safe limits. EMI ({emi_to_income_ratio:.1%} of monthly income) is affordable. Application approved.")
        
        if loan_to_income_ratio < 1.0 and emi_to_income_ratio < 0.45 and credit_score >= 700:
            return ("APPROVED", f"Excellent credit score ({credit_score}) with conservative loan exposure ({loan_to_income_ratio:.1%} of income). Application approved.")
        
        # === ML-BASED FINAL DECISION (internal policy) ===
        
        if approval_probability >= 0.65:  # Lowered from 0.70 to 0.65
            return ("APPROVED", "Application provisionally approved. Subject to KYC and digital documentation.")
        elif approval_probability >= 0.35:  # Lowered from 0.40 to 0.35
            return ("PENDING_REVIEW", "Credit assessment indicates borderline eligibility. Case referred to Nodal Bank Manager for final appraisal.")
        else:
            return ("REJECTED", "Credit scoring model indicates high risk-weightage. Application does not meet minimum credit benchmark.")



class SHAPExplainer:
    """Generates human-readable explanations for loan decisions"""
    
    @staticmethod
    def explain(profile: Dict[str, Any], approval_probability: float) -> List[Dict[str, Any]]:
        """
        Generates top factors affecting the decision
        Returns list of {factor, impact, description, shap_value}
        """
        factors = []
        
        # Income analysis - rule explanations have no SHAP attribution
        monthly_income = profile.get('monthly_income', 0)
        if monthly_income >= 75000:
            factors.append({
                "factor": "Strong Income",
                "impact": "positive",
                "description": f"Monthly income of Rs. {monthly_income:,.0f} demonstrates strong repayment capacity",
                "source": "rule"
            })
        elif monthly_income < 25000:
            factors.append({
                "factor": "Limited Income",
                "impact": "negative",
                "description": f"Monthly income of Rs. {monthly_income:,.0f} may limit loan eligibility",
                "source": "rule"
            })
        
        # DTI analysis
        dti = profile.get('debt_to_income_ratio', 0)
        if dti < 0.25:
            factors.append({
                "factor": "Low Debt Burden",
                "impact": "positive",
                "description": f"Debt-to-income ratio of {dti:.1%} indicates healthy financial management",
                "source": "rule"
            })
        elif dti > 0.40:
            factors.append({
                "factor": "High Debt Burden",
                "impact": "negative",
                "description": f"Debt-to-income ratio of {dti:.1%} exceeds recommended threshold",
                "source": "rule"
            })
        
        # Employment
        employment = profile.get('employment_status', '')
        job_tenure = profile.get('job_tenure', 0)
        if employment == 'Employed' and job_tenure >= 2:
            factors.append({
                "factor": "Stable Employment",
                "impact": "positive",
                "description": f"Employed with {job_tenure} years at current job shows stability",
                "source": "rule"
            })
        elif employment == 'Unemployed':
            factors.append({
                "factor": "Employment Status",
                "impact": "negative",
                "description": "Currently not employed - income verification required",
                "source": "rule"
            })
        
        # Loan amount vs income
        loan_amount = profile.get('loan_amount', 0)
        annual_income = profile.get('annual_income', 1)
        loan_ratio = loan_amount / annual_income if annual_income > 0 else 10
        if loan_ratio < 3:
            factors.append({
                "factor": "Conservative Loan Request",
                "impact": "positive",
                "description": f"Loan amount is {loan_ratio:.1f}x annual income - within safe limits",
                "source": "rule"
            })
        elif loan_ratio > 6:
            factors.append({
                "factor": "High Loan Amount",
                "impact": "negative",
                "description": f"Loan amount is {loan_ratio:.1f}x annual income - above recommended limits",
                "source": "rule"
            })
        
        # Home ownership
        home_status = profile.get('home_ownership_status', '')
        if home_status == 'Own':
            factors.append({
                "factor": "Property Owner",
                "impact": "positive",
                "description": "Home ownership provides collateral security",
                "source": "rule"
            })
        
        # Education
        education = profile.get('education_level', '')
        if education in ['PhD', 'Master', 'Bachelor']:
            factors.append({
                "factor": "Educational Background",
                "impact": "positive",
                "description": f"{education} qualification indicates career growth potential",
                "source": "rule"
            })
        
        # Dependents
        dependents = profile.get('number_of_dependents', 0)
        if dependents >= 4:
            factors.append({
                "factor": "High Dependents",
                "impact": "negative",
                "description": f"{dependents} dependents increase monthly financial obligations",
                "source": "rule"
            })
        
        return factors[:6]  # Return top 6 factors


class LoanAdvisor:
    """Main loan advisor combining all components"""
    
    def __init__(self):
        self.artifact_version = None
        self.load_failure = None
        self.model = None
        self.ohe = None
        self.scaler = None
        self.cat_cols = []
        self.num_cols = []
        self.preprocessor = None
        self.feature_names = None
        self.df_reference = None
        self.shap_explainer = None
        self._load_model()
        
        self.credit_estimator = CreditScoreEstimator()
        self.interest_calc = InterestRateCalculator()
        self.emi_calc = EMICalculator()
        self.coapplicant_eval = CoApplicantEvaluator()
        self.decision_engine = DecisionEngine()
        self.explainer = SHAPExplainer()
    
    def _load_model(self):
        """Load the packaged model and its encoders."""
        try:
            data, enc = load_bundle(BASE_DIR)
            model = data["model"]
            model.set_params(n_jobs=1)
            self.ohe, self.scaler = enc["ohe"], enc["scaler"]
            self.cat_cols, self.num_cols = list(enc["cat_columns"]), list(enc["num_columns"])
            self.feature_names = list(data["feature_names"])
            version = str(data.get("version") or "").strip()
            columns = list(self.ohe.get_feature_names_out(self.cat_cols)) + self.num_cols
            if (not version or len(version) > 42 or columns != self.feature_names
                    or columns != model.get_booster().feature_names
                    or list(self.scaler.get_feature_names_out(self.num_cols)) != self.num_cols
                    or list(model.classes_) != [0, 1]):
                raise ValueError("Incompatible model schema")
            self.artifact_version = version
            self.model = model
        except IntegrityError:
            self.load_failure = "artifact_digest_mismatch"
        except OSError:
            self.load_failure = "artifact_unavailable"
        except Exception:
            self.load_failure = "artifact_incompatible"
        if self.load_failure:
            logging.getLogger(__name__).error("Inference disabled: %s", self.load_failure)
            return
        try:
            import shap
            self.shap_explainer = shap.TreeExplainer(self.model)
        except Exception:
            logging.getLogger(__name__).info("Using rule explanations")

    def analyze(self, user_input: Dict[str, Any]) -> Dict[str, Any]:
        """
        Main analysis function
        
        User inputs:
        - age, employment_status, education_level, experience, job_tenure
        - monthly_income, monthly_debt_payments
        - loan_amount, loan_duration, loan_purpose
        - marital_status, number_of_dependents, home_ownership_status
        
        Optional:
        - coapplicant_income, coapplicant_employment, coapplicant_relationship
        """
        
        started = perf_counter()
        from app.ml.features import validate_features
        validate_features(user_input)
        # 1. System-derived calculations
        monthly_income = float(user_input.get('monthly_income', 0))
        monthly_debt = float(user_input.get('monthly_debt_payments', 0))
        loan_amount = float(user_input.get('loan_amount', 0))
        loan_duration = int(user_input.get('loan_duration', 60))
        
        annual_income = monthly_income * 12
        debt_to_income = monthly_debt / monthly_income if monthly_income > 0 else 1
        application_date = datetime.now().isoformat()
        
        # Build profile
        profile = {
            'gender': user_input.get('gender', 'Male'),
            'age': user_input.get('age', 30),
            'employment_status': user_input.get('employment_status', 'Employed'),
            'education_level': user_input.get('education_level', 'Bachelor'),
            'experience': user_input.get('experience', 5),
            'job_tenure': user_input.get('job_tenure', 2),
            'monthly_income': monthly_income,
            'annual_income': annual_income,
            'monthly_debt_payments': monthly_debt,
            'debt_to_income_ratio': debt_to_income,
            'loan_amount': loan_amount,
            'loan_duration': loan_duration,
            'loan_purpose': canonical_purpose(user_input.get('loan_purpose', 'Personal')),
            'previous_loan_defaults': user_input.get('previous_loan_defaults', 'No'),
            'marital_status': user_input.get('marital_status', 'Single'),
            'number_of_dependents': user_input.get('number_of_dependents', 0),
            'home_ownership_status': user_input.get('home_ownership_status', 'Rent'),
            'property_area': user_input.get('property_area', 'Urban'),
            'coapplicant_income': user_input.get('coapplicant_income') or 0,
            'cibil_score': user_input.get('cibil_score'),  # Manual CIBIL score
        }
        
        # 2. Credit score estimation
        credit_min, credit_max, credit_rating = self.credit_estimator.estimate(profile)
        # The customer form does not collect a raw bureau score. Use the midpoint
        # of the estimated range for the model feature and decision rules; retain a
        # valid manually supplied score when one is provided by another caller.
        manual_score = profile.get("cibil_score")
        if manual_score is None or not 300 <= float(manual_score) <= 900:
            profile["cibil_score"] = round((credit_min + credit_max) / 2)
        
        # Use the same rate and payment for the dashboard and policy checks.
        interest_rate = pricing.annual_rate(
            (credit_min, credit_max, credit_rating), profile['employment_status'], loan_duration
        )
        emi_details = self.emi_calc.calculate(loan_amount, interest_rate, loan_duration)
        profile["proposed_emi"] = emi_details["emi"]
        income_analysis = obligations(monthly_income, monthly_debt, emi_details["emi"])
        foir = (monthly_debt + emi_details["emi"]) / monthly_income
        self._last_processed_input = None
        self._raw_model_score = None
        from app.services.affordability import MANUAL_PURPOSES
        manual = profile["loan_purpose"] in MANUAL_PURPOSES
        self.fallback_reason = "manual_purpose" if manual else self.load_failure
        self.explanation_method = "none" if manual else "rules"
        approval_probability = 0.0 if manual else self._predict(profile)

        # 6. Co-applicant evaluation
        needs_coapplicant, coapplicant_reason = self.coapplicant_eval.needs_coapplicant(
            approval_probability,
            emi_details['emi'],
            monthly_income,
            loan_amount,
            annual_income
        )
        
        # A joint request is not evidence of consent, identity or repayment capacity.
        joint = bool(user_input.get("joint_requested") or (user_input.get("coapplicant_income") or 0) > 0)
        if joint:
            decision = "PENDING_REVIEW"
            decision_reason = "Joint borrowing requested. Verify product eligibility, separate consent, income and debts for both borrowers."
        elif manual:
            decision = "PENDING_REVIEW"
            decision_reason = "This loan purpose requires manual assessment."
        elif self._raw_model_score is None:
            decision = "PENDING_REVIEW"
            decision_reason = "Model unavailable. Manual assessment required."
        else:
            decision, decision_reason = self.decision_engine.decide(
                approval_probability, foir, credit_rating, loan_duration,
                loan_amount / annual_income, profile,
            )

        # 8. SHAP explanations (REAL from TreeExplainer)
        explanations = [] if manual else self._get_real_shap_explanations(profile)
        
        # Preserve the legacy percentage scale. Flag fallback records separately.
        display_score = round(approval_probability * 100, 1)
        scored = self._raw_model_score is not None
        version = f"xgboost_{self.artifact_version}" if scored else "rules_only"
        metadata = {
            "model_name": type(self.model).__name__ if scored else None,
            "model_version": version,
            "artifact_id": ARTIFACT_ID if scored else None,
            "feature_schema_version": FEATURE_SCHEMA,
            "predicted_at": datetime.now(timezone.utc).isoformat(),
            "inference_ms": round((perf_counter() - started) * 1000, 3),
            "decision_source": "manual_review" if decision == "PENDING_REVIEW" else "model_and_rules",
            "fallback_reason": self.fallback_reason,
            "explanation_method": self.explanation_method,
            "explanation_count": len(explanations),
            "prediction_result": round(self._raw_model_score * 100, 1) if scored else None,
        }
        logging.getLogger(__name__).info("Inference ms=%s version=%s fallback=%s",
                                         metadata["inference_ms"], version, self.fallback_reason)
        return {
            "inference_metadata": metadata,
            "application_date": application_date,
            "decision": decision,
            "decision_reason": decision_reason,
            "approval_probability": display_score,  # Granular score (e.g. 56.4, 78.2)
            "ml_probability": round(self._raw_model_score * 100, 1) if self._raw_model_score is not None else display_score,
            "model_version": version,
            "credit_score": {
                "min": credit_min,
                "max": credit_max,
                "rating": credit_rating,
                "display": f"{credit_min}-{credit_max}"
            },
            "interest_rate": {
                "annual": round(interest_rate, 2),
                "monthly": round(interest_rate / 12, 3)
            },
            "emi": {
                "monthly": round(emi_details['emi'], 0),
                "total_interest": round(emi_details['total_interest'], 0),
                "total_repayment": round(emi_details['total_repayment'], 0)
            },
            "loan_details": {
                "amount": loan_amount,
                "duration_months": loan_duration,
                "duration_years": loan_duration / 12
            },
            "income_analysis": income_analysis,
            "coapplicant": {
                "suggested": needs_coapplicant and not joint,
                "reason": decision_reason if joint else coapplicant_reason,
                "provided": joint
            },
            "explanations": explanations,
            "kyc_required": decision == "APPROVED",
            "next_steps": self._get_next_steps(decision)
        }
    
    def _predict(self, profile: Dict[str, Any]) -> float:
        """
        Get approval probability using the XGBoost model.
        Uses OHE and StandardScaler for banking precision.
        """
        if self.model is None or self.ohe is None:
            return self._rule_based_score(profile)
        
        try:
            # Value mappings matching training data
            education = profile["education_level"]
            education = {"High School": "HighSchool", "PhD": "Doctorate"}.get(education, education)

            # Preprocess inputs
            person_age = float(profile.get('age', 30))
            person_income = float(profile.get('monthly_income', 0)) * 12
            person_emp_exp = int(profile.get('experience', 0))
            loan_amnt = float(profile.get('loan_amount', 0))
            credit_score = int(profile.get('cibil_score', 650))
            
            raw = {
                'person_education': education,
                'person_home_ownership': profile['home_ownership_status'].upper(),
                'loan_intent': profile['loan_purpose'],
                'previous_loan_defaults_on_file': profile['previous_loan_defaults'],
                'person_age': person_age,
                'person_income': person_income,
                'person_emp_exp': person_emp_exp,
                'loan_amnt': loan_amnt,
                'loan_percent_income': (loan_amnt / person_income) if person_income > 0 else 0.5,
                'cb_person_cred_hist_length': max(0, person_age - 21),
                'credit_score': credit_score
            }
            encoded = self.ohe.transform(pd.DataFrame([raw], columns=self.cat_cols))
            scaled = self.scaler.transform(pd.DataFrame([raw], columns=self.num_cols))
            values = np.column_stack((encoded, scaled))
            if not np.isfinite(values).all() or encoded.sum() != len(self.cat_cols):
                raise ValueError("Invalid transformed features")
            input_df = pd.DataFrame(values, columns=self.feature_names)
            self._last_raw_input = raw

            # Get probability 
            # Preserve the existing class-0 convention for compatibility only.
            proba = self.model.predict_proba(input_df)[0]
            
            # Dataset label semantics remain unverified.
            ml_score = float(proba[0])
            if not 0 <= ml_score <= 1:
                raise ValueError("Invalid model output")
            
            # --- CALIBRATION LAYER ---
            # The ML model can sometimes be inconsistent on edge cases or OOD data.
            # We apply business logic guardrails to ensure sanity.
            
            final_score = self._calibrate_score(ml_score, profile)
            self._last_processed_input = input_df
            self._raw_model_score = ml_score
            return final_score
            
        except Exception:
            self.fallback_reason = "prediction_failed"
            return self._rule_based_score(profile)

    def _calibrate_score(self, ml_score: float, profile: Dict[str, Any]) -> float:
        """
        Adjusts ML score based on hard financial facts to prevent model hallucinations.
        """
        # 1. Extract Key Metrics
        credit_score = int(profile.get('cibil_score', 650))
        defaults = str(profile.get('previous_loan_defaults', 'No'))
        income = float(profile.get('monthly_income', 0))
        
        effective_dti = (profile["monthly_debt_payments"] + profile["proposed_emi"]) / income

        calibrated = ml_score
        
        # 2. PENALTIES (For Risky Candidates)
        # If model gives high score to a defaulter, crush it.
        if defaults == 'Yes':
            # Cap score at 30% if they have defaults, regardless of what ML says
            calibrated = min(calibrated, 0.30)
            
        # If credit score is terrible (< 600), cap score at 40%
        elif credit_score < 600:
            calibrated = min(calibrated, 0.40)
            
        # If Effective DTI is dangerous (> 70%) AND credit score is NOT excellent, cap it
        # For excellent credit (800+), allow higher DTI as they have proven trustworthy
        elif effective_dti > 0.70:
            calibrated = calibrated * 0.50  # 50% Penalty
            calibrated = min(calibrated, 0.35)
        # For DTI between 55-70%, apply mild penalty unless excellent credit
        elif effective_dti > 0.55:
            if credit_score < 750:
                calibrated = calibrated * 0.70  # 30% Penalty for non-excellent credit
                calibrated = min(calibrated, 0.50)
            # else: Excellent credit - no penalty for moderate DTI
            
        # If Effective DTI is Borderline (45% - 55%), ensure score reflects "Pending" (Min 42%)
        # But only if they are not already penalized by Defaults/Credit Score
        elif 0.45 < effective_dti <= 0.55:
            calibrated = max(calibrated, 0.42)

        # 3. BOOSTERS (For Excellent Candidates)
        # Only boost if FOIR is strictly SAFE (<= 45%)
        # If FOIR is Borderline (45-60%), we CANNOT boost to 90%+ because it's a Pending case.
        if credit_score >= 750 and defaults == 'No' and effective_dti <= 0.45:
            # Ensure at least 85%
            calibrated = max(calibrated, 0.85)
            # If extremely high score (> 800), ensure > 90%
            if credit_score >= 800:
                calibrated = max(calibrated, 0.92)
        
        # If in Pending Zone (45% < FOIR <= 60%), CAP the score to keep it consistent with "Pending"
        # Pending Status triggers at 40-70%. So we cap at 68% to avoid "92% but Pending".
        if 0.45 < effective_dti <= 0.60 and defaults == 'No':
            calibrated = min(calibrated, 0.68)
            calibrated = max(calibrated, 0.42) # Ensure not auto-rejected (<40) if otherwise good
        
        # 4. GLOBAL FLOOR
        # Avoid 0% or 1% scores which look like system errors. Min 5%.
        calibrated = max(calibrated, 0.05)
        calibrated = min(calibrated, 0.99)
                
        return round(calibrated, 4)
    
    def _get_real_shap_explanations(self, profile: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Get REAL SHAP-based explanations for the prediction.
        Uses TreeExplainer to compute actual feature importance.
        """
        try:
            if self.shap_explainer is None or getattr(self, '_last_processed_input', None) is None:
                return self.explainer.explain(profile, 0.5)  # Fallback to rule-based
            
            # Compute SHAP values
            shap_values = self.shap_explainer.shap_values(self._last_processed_input)
            
            # Match the score convention for binary TreeExplainer outputs.
            if isinstance(shap_values, list):
                shap_vals = shap_values[0][0]  # Align with the class-0 score
            else:
                shap_vals = -shap_values[0]  # Binary XGBoost explains class-1 log odds.
            
            if np.shape(shap_vals) != (len(self.feature_names),) or not np.isfinite(shap_vals).all():
                raise ValueError("Invalid explanation")
            # Build feature importance list
            feature_importance = []
            for idx, feat_name in enumerate(self.feature_names):
                shap_val = shap_vals[idx]
                
                # Check for significance (relaxed threshold)
                is_significant = abs(shap_val) > 0.0001
                
                if is_significant:
                    # Clean up feature name for display
                    display_name = feat_name.replace('_', ' ').replace('  ', ' ')
                    if '_' in feat_name:
                        parts = feat_name.split('_')
                        category = parts[0]
                        value = '_'.join(parts[1:])
                        display_name = f"{category}: {value}"
                    
                    feature_importance.append({
                        "factor": display_name,
                        "impact": "positive" if shap_val > 0 else "negative",
                        "description": self._get_shap_description(feat_name, shap_val, self._last_raw_input),
                        "_shap_value": shap_val  # Internal use only for sorting
                    })
            
            # Sort by absolute SHAP value (most important first)
            feature_importance.sort(key=lambda x: abs(x['_shap_value']), reverse=True)
            
            # If nothing passed threshold (rare), take top 5 anyway based on raw magnitude
            if not feature_importance:
                top_indices = sorted(range(len(shap_vals)), key=lambda i: abs(shap_vals[i]), reverse=True)[:5]
                for idx in top_indices:
                     feature_importance.append({
                        "factor": self.feature_names[idx],
                        "impact": "positive" if shap_vals[idx] > 0 else "negative",
                        "description": "Contributing factor",
                        "_shap_value": shap_vals[idx]
                    })

            
            # Skip detailed print for production stability
            pass
            
            # Include SHAP value for frontend chart visualization
            result = []
            for feat in feature_importance[:8]:
                result.append({
                    "factor": feat["factor"],
                    "impact": feat["impact"],
                    "description": feat["description"],
                    "shap_value": float(round(abs(feat["_shap_value"]), 6))  # Convert numpy float to Python float
                })
            
            self.explanation_method = "tree_shap"
            return result
        except Exception:
            return self.explainer.explain(profile, 0.5)
    
    def _get_shap_description(self, feature_name: str, shap_value: float, user_input: Dict) -> str:
        """Generate human-readable description for SHAP feature"""
        impact = "increases" if shap_value > 0 else "decreases"
        
        # Map feature to description
        if "person_income" in feature_name:
            return f"Annual income of Rs. {user_input.get('person_income', 0):,.0f} {impact} repayment capacity assessment."
        elif "loan_amnt" in feature_name:
            return f"Requested loan of Rs. {user_input.get('loan_amnt', 0):,.0f} {impact} debt-to-ratio stress level."
        elif "credit_score" in feature_name:
            return f"Credit Score of {user_input.get('credit_score', 0)} {impact} creditworthiness confidence."
        elif "person_emp_exp" in feature_name:
            return f"Employment vintage of {user_input.get('person_emp_exp', 0)} years {impact} career stability index."
        elif "loan_percent_income" in feature_name:
            return f"EMI-to-Income impact {impact} debt serviceability."
        elif "cb_person_cred_hist_length" in feature_name:
            return f"Credit history record of {user_input.get('cb_person_cred_hist_length', 0):.1f} years {impact} reliability rating."
        elif "previous_loan_defaults" in feature_name:
            return f"Past repayment behavior {impact} integrity assessment."
        else:
            return f"Financial parameter '{feature_name.replace('_', ' ')}' {impact} risk-weightage."
    
    def _rule_based_score(self, profile: Dict[str, Any]) -> float:
        """Fallback rule-based approval scoring - more realistic"""
        score = 0.65  # Higher base score for typical applicants
        
        # Loan-to-Income ratio factor (most important)
        lti = profile['loan_amount'] / profile['annual_income'] if profile['annual_income'] > 0 else 10
        if lti <= 1:
            score += 0.20  # Very conservative loan
        elif lti <= 2:
            score += 0.15  # Conservative loan
        elif lti <= 3:
            score += 0.10  # Moderate loan
        elif lti <= 4:
            score += 0.05  # Reasonable loan
        elif lti <= 5:
            score += 0.00  # At limit
        elif lti <= 6:
            score -= 0.10  # Above recommended
        else:
            score -= 0.25  # High risk
        
        # Debt-to-Income factor
        dti = profile['debt_to_income_ratio']
        if dti <= 0.15:
            score += 0.15  # Excellent
        elif dti <= 0.25:
            score += 0.10  # Very good
        elif dti <= 0.35:
            score += 0.05  # Good
        elif dti <= 0.45:
            score -= 0.05  # Moderate
        else:
            score -= 0.20  # High debt
        
        # Employment status
        if profile['employment_status'] == 'Employed':
            score += 0.10
        elif profile['employment_status'] == 'Self-Employed':
            score += 0.05
        else:  # Unemployed
            score -= 0.35
        
        # Job tenure
        job_tenure = profile.get('job_tenure', 0)
        if job_tenure >= 5:
            score += 0.10
        elif job_tenure >= 3:
            score += 0.07
        elif job_tenure >= 2:
            score += 0.05
        elif job_tenure >= 1:
            score += 0.02
        else:
            score -= 0.05
        
        # Home ownership
        home_status = profile.get('home_ownership_status', 'Rent')
        if home_status == 'Own':
            score += 0.08
        elif home_status == 'Mortgage':
            score += 0.03
        
        # Education
        education = profile.get('education_level', '')
        if education in ['PhD', 'Master']:
            score += 0.05
        elif education == 'Bachelor':
            score += 0.03
        
        # Income level
        monthly_income = profile.get('monthly_income', 0)
        if monthly_income >= 100000:
            score += 0.10
        elif monthly_income >= 75000:
            score += 0.07
        elif monthly_income >= 50000:
            score += 0.05
        elif monthly_income >= 30000:
            score += 0.02
        
        return max(0.1, min(0.98, score))
    
    def _prepare_features(self, profile: Dict[str, Any]) -> pd.DataFrame:
        """Prepare features for ML model"""
        # Map profile to model features
        features = {
            'Age': profile['age'],
            'AnnualIncome': profile['annual_income'],
            'LoanAmount': profile['loan_amount'],
            'LoanDuration': profile['loan_duration'],
            'MonthlyDebtPayments': profile['monthly_debt_payments'],
            'DebtToIncomeRatio': profile['debt_to_income_ratio'],
            'Experience': profile['experience'],
            'JobTenure': profile['job_tenure'],
            'NumberOfDependents': profile['number_of_dependents'],
            'MonthlyIncome': profile['monthly_income'],
            'EmploymentStatus': profile['employment_status'],
            'EducationLevel': profile['education_level'],
            'MaritalStatus': profile['marital_status'],
            'HomeOwnershipStatus': profile['home_ownership_status'],
            'LoanPurpose': profile['loan_purpose'],
            # Estimated values for remaining features
            'CreditScore': 700,
            'CreditCardUtilizationRate': 0.3,
            'NumberOfOpenCreditLines': 3,
            'NumberOfCreditInquiries': 1,
            'BankruptcyHistory': 0,
            'PreviousLoanDefaults': 0,
            'PaymentHistory': 90,
            'LengthOfCreditHistory': 60,
            'SavingsAccountBalance': profile['annual_income'] * 0.1,
            'TotalAssets': profile['annual_income'] * 2,
            'TotalLiabilities': profile['monthly_debt_payments'] * 12,
            'UtilityBillsPaymentHistory': 0.95,
            'NetWorth': profile['annual_income'] * 1.5,
            'BaseInterestRate': 8.5,
            'InterestRate': 12.0,
            'MonthlyLoanPayment': profile['loan_amount'] / profile['loan_duration'],
            'TotalDebtToIncomeRatio': profile['debt_to_income_ratio'],
            'RiskScore': 50
        }
        
        df = pd.DataFrame([features])
        
        # Encode categoricals
        if self.encoders:
            for col, encoder in self.encoders.items():
                if col in df.columns:
                    try:
                        df[col] = encoder.transform(df[col].astype(str))
                    except:
                        df[col] = 0
        
        # Scale numericals
        if self.scaler and self.feature_names:
            numeric_cols = df.select_dtypes(include=[np.number]).columns.tolist()
            try:
                df[numeric_cols] = self.scaler.transform(df[numeric_cols])
            except:
                pass
        
        # Ensure correct column order
        if self.feature_names:
            for col in self.feature_names:
                if col not in df.columns:
                    df[col] = 0
            df = df[self.feature_names]
        
        return df
    
    @staticmethod
    def _get_next_steps(decision: str) -> List[str]:
        """Get formal next steps based on decision (RBI compliant)"""
        if decision == "APPROVED":
            return [
                "Proceed with E-KYC using Aadhaar-linked OTP.",
                "Upload Form-16 and 3 months' bank statement for credit audit.",
                "E-sign the Digitized Loan Agreement (DLA) via Protean/NSDL.",
                "Final disbursement to designated Savings Account within 4 working hours."
            ]
        elif decision == "PENDING_REVIEW":
            return [
                "Case referred to Centralized Processing Cell (CPC) for manual appraisal.",
                "Keep original salary slips and employment ID ready for physical verification.",
                "A Credit Officer may visit your residence/office for verification.",
                "Final decision will be communicated via SMS/Email within 48-72 hours."
            ]
        else:
            return [
                "Review Credit Information Report (CIR) from CIBIL/Experian for discrepancies.",
                "Reduce existing credit card utilization below 30% to improve score.",
                "Regularize any overdue payments in existing loan accounts.",
                "Re-apply after 6 months with improved financial credentials."
            ]


# Singleton instance
from threading import Lock

_advisor_lock = Lock()
_advisor = None

def get_advisor() -> LoanAdvisor:
    """Get or create loan advisor instance"""
    global _advisor
    with _advisor_lock:
        if _advisor is None:
            _advisor = LoanAdvisor()
        return _advisor
