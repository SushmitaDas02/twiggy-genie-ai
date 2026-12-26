import { useEffect, useState } from "react";
import { CircleUserRound, Save } from "lucide-react";

import { ErrorState } from "../components/Feedback";
import { useAuth } from "../contexts/AuthContext";
import { useToast } from "../contexts/ToastContext";
import { getApiErrorMessage } from "../services/api";
import { updateProfile } from "../services/authService";

const DIETS = [
  ["veg", "Vegetarian"],
  ["jain", "Jain"],
  ["eggetarian", "Eggetarian"],
  ["nonveg", "Non-vegetarian"],
];

export function ProfilePage() {
  const { user, setUser } = useAuth();
  const { showToast } = useToast();
  const [form, setForm] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!user) return;
    setForm({
      name: user.name,
      email: user.email,
      address: user.address,
      city: user.city,
      diet: user.diet,
      allergens: user.allergens.join(", "),
      budget: String(user.default_budget),
    });
  }, [user]);

  function update(field) {
    return (event) => setForm((current) => ({ ...current, [field]: event.target.value }));
  }

  async function submit(event) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      const updated = await updateProfile({
        name: form.name.trim(),
        email: form.email.trim(),
        address: form.address.trim(),
        city: form.city.trim(),
        diet: form.diet,
        allergens: form.allergens.split(",").map((item) => item.trim()).filter(Boolean),
        budget: Number(form.budget),
      });
      setUser(updated);
      showToast("Your profile has been saved.");
    } catch (requestError) {
      setError(getApiErrorMessage(requestError, "Your profile couldn’t be saved."));
    } finally {
      setSaving(false);
    }
  }

  if (!form) return null;

  return (
    <div className="page-wrap page-content max-w-4xl">
      <div className="page-title-row">
        <div>
          <p className="eyebrow">Your details</p>
          <h1>Profile & preferences</h1>
          <p className="section-subtitle">Keep your delivery and food preferences up to date.</p>
        </div>
        <span className="profile-icon"><CircleUserRound size={23} /></span>
      </div>
      {error && <ErrorState compact message={error} />}
      <form className="profile-form" onSubmit={submit}>
        <section>
          <div className="profile-section-heading">
            <h2>About you</h2>
            <p>Your account details for orders and delivery.</p>
          </div>
          <div className="profile-fields">
            <label className="form-field" htmlFor="profile-name"><span>Name</span><input id="profile-name" onChange={update("name")} required value={form.name} /></label>
            <label className="form-field" htmlFor="profile-email"><span>Email</span><input autoComplete="email" id="profile-email" onChange={update("email")} required type="email" value={form.email} /></label>
            <label className="form-field span-two" htmlFor="profile-address"><span>Delivery address</span><textarea id="profile-address" maxLength={500} onChange={update("address")} required rows={3} value={form.address} /></label>
            <label className="form-field" htmlFor="profile-city"><span>City</span><input id="profile-city" onChange={update("city")} required value={form.city} /></label>
          </div>
        </section>
        <section className="border-t border-stone-100">
          <div className="profile-section-heading">
            <h2>Food preferences</h2>
            <p>These details are saved to your backend profile.</p>
          </div>
          <div className="profile-fields">
            <label className="form-field" htmlFor="profile-diet">
              <span>Diet preference</span>
              <select id="profile-diet" onChange={update("diet")} required value={form.diet}>
                {DIETS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <label className="form-field" htmlFor="profile-budget">
              <span>Default budget (₹)</span>
              <input id="profile-budget" min="1" onChange={update("budget")} required type="number" value={form.budget} />
            </label>
            <label className="form-field span-two" htmlFor="profile-allergens">
              <span>Allergens <span className="optional-label">comma separated</span></span>
              <input id="profile-allergens" onChange={update("allergens")} placeholder="e.g. peanuts, sesame" value={form.allergens} />
            </label>
          </div>
          <p className="profile-note">
            Menu allergens and dietary labels are shown when supplied by the backend. Verify ingredients with the restaurant when needed.
          </p>
        </section>
        <div className="flex justify-end border-t border-stone-100 pt-5">
          <button className="button-primary" disabled={saving} type="submit">
            <Save size={16} /> {saving ? "Saving…" : "Save changes"}
          </button>
        </div>
      </form>
    </div>
  );
}
