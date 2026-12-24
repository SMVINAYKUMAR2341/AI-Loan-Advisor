import { useId, useState } from "react";

export const validMobile = (value: string) => /^[6-9][0-9]{9}$/.test(value);

export function ParticipantMobile({label, value, onChange}: {
  label: string; value: string; onChange: (value: string) => void;
}) {
  const id = useId();
  const [touched, touch] = useState(false);
  const error = !value ? "Enter their mobile number." :
    !/^[0-9]+$/.test(value) ? "Use digits only." :
    !/^[6-9]/.test(value) ? "Indian mobile numbers start with 6, 7, 8 or 9." :
    !validMobile(value) ? "Enter exactly 10 digits after +91." : "";
  const invalid = touched && !!error;
  return <div className="min-w-0">
    <label htmlFor={id}>{label}</label>
    <div className={"mt-1 flex items-center overflow-hidden rounded-xl border bg-slate-950 focus-within:ring-2 focus-within:ring-teal-400 " +
      (invalid ? "border-rose-400" : "border-slate-600")}>
      <span className="border-r border-slate-700 px-3 py-2 font-medium text-slate-200">+91</span>
      <input id={id} name="mobile" type="tel" inputMode="numeric" autoComplete="off" required
        className="w-full min-w-0 bg-transparent px-3 py-2 tabular-nums text-white outline-none"
        placeholder="98765 43210" pattern="[6-9][0-9]{9}" value={value}
        aria-invalid={invalid} aria-describedby={id+"-hint"} onBlur={()=>touch(true)}
        onInvalid={e=>{e.preventDefault(); touch(true); e.currentTarget.focus();}}
        onChange={e=>{
          const digits = e.target.value.replace(/[\s()-]/g,"").replace(/^(?:\+91|91(?=\d{10}$)|0(?=\d{10}$))/, "");
          touch(true);
          onChange(digits);
        }}/>
    </div>
    <p id={id+"-hint"} aria-live="polite" className={"mt-1 text-xs "+(invalid ? "text-rose-300" : "text-slate-400")}>
      {invalid ? error : "10 digits starting with 6–9. +91 is already included."}
    </p>
  </div>;
}
