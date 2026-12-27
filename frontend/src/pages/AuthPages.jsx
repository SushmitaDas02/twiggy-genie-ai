import { useState } from "react";
import { ArrowLeft, ArrowRight, Eye, EyeOff, Sparkles } from "lucide-react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { useAuth } from "../contexts/AuthContext";
import { useToast } from "../contexts/ToastContext";
import { getApiErrorMessage } from "../services/api";
import { SUPPORTED_CITIES } from "../utils/cities";

function AuthFrame({ children, eyebrow, title, description, footer }) {
  return (
    <div className="auth-page">
      <div className="auth-visual">
        <Link aria-label="Twiggy Genie home" className="brand-lockup" to="/">
          <span className="brand-mark"><Sparkles size={20} /></span>
          <span className="brand-wordmark">twiggy<span>genie</span></span>
        </Link>
        <div className="auth-visual-copy">
          <span className="hero-kicker"><Sparkles size={14} /> Your table is waiting</span>
          <h1>A little more<br /><span>magic on the menu.</span></h1>
          <p>Find something lovely to eat, and let Genie help with the details.</p>
        </div>
        <div className="auth-visual-plate" aria-hidden="true">
          <span className="auth-plate-ring"><span>✦</span></span>
        </div>
        <Link className="auth-back-link" to="/"><ArrowLeft size={15} /> Back to exploring</Link>
      </div>
      <div className="auth-form-side">
        <div className="auth-form-wrap">
          <p className="eyebrow">{eyebrow}</p>
          <h2>{title}</h2>
          <p className="auth-description">{description}</p>
          {children}
          <div className="auth-switch">{footer}</div>
        </div>
      </div>
    </div>
  );
}

function PasswordField({ id = "password", label = "Password", value, onChange, autoComplete = "current-password" }) {
  const [visible, setVisible] = useState(false);
  return (
    <label className="form-field">
      <span>{label}</span>
      <span className="password-wrap">
        <input
          autoComplete={autoComplete}
          id={id}
          minLength={8}
          onChange={onChange}
          required
          type={visible ? "text" : "password"}
          value={value}
        />
        <button
          aria-label={visible ? "Hide password" : "Show password"}
          className="password-toggle"
          onClick={() => setVisible((current) => !current)}
          type="button"
        >
          {visible ? <EyeOff size={17} /> : <Eye size={17} />}
        </button>
      </span>
    </label>
  );
}

export function LoginPage() {
  const { login } = useAuth();
  const { showToast } = useToast();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      await login({ email: email.trim(), password });
      showToast("Welcome back.");
      navigate(location.state?.from?.pathname || "/", { replace: true });
    } catch (requestError) {
      setError(getApiErrorMessage(requestError, "We couldn’t sign you in. Check your details and try again."));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthFrame
      description="Sign in to pick up where you left off."
      eyebrow="Welcome back"
      footer={<>New to Twiggy? <Link to="/signup">Create an account <ArrowRight size={14} /></Link></>}
      title="Come on in."
    >
      <form className="auth-form" onSubmit={submit}>
        {error && <p className="form-error" role="alert">{error}</p>}
        <label className="form-field" htmlFor="email">
          <span>Email address</span>
          <input
            autoComplete="email"
            id="email"
            onChange={(event) => setEmail(event.target.value)}
            required
            type="email"
            value={email}
          />
        </label>
        <PasswordField id="password" label="Password" onChange={(event) => setPassword(event.target.value)} value={password} />
        <button className="button-primary auth-submit" disabled={submitting} type="submit">
          {submitting ? "Signing you in…" : "Sign in"} <ArrowRight size={16} />
        </button>
      </form>
    </AuthFrame>
  );
}

export function SignupPage() {
  const { signup } = useAuth();
  const { showToast } = useToast();
  const navigate = useNavigate();
  const location = useLocation();
  const [form, setForm] = useState({
    name: "",
    email: "",
    password: "",
    address: "",
    city: SUPPORTED_CITIES[0],
    diet: "veg",
    allergens: "",
    budget: "",
  });
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  function update(field) {
    return (event) => setForm((current) => ({ ...current, [field]: event.target.value }));
  }

  async function submit(event) {
    event.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      await signup({
        ...form,
        email: form.email.trim(),
        budget: Number(form.budget),
        allergens: form.allergens
          .split(",")
          .map((allergen) => allergen.trim())
          .filter(Boolean),
      });
      showToast("Your Twiggy account is ready.");
      navigate(location.state?.from?.pathname || "/", { replace: true });
    } catch (requestError) {
      setError(getApiErrorMessage(requestError, "We couldn’t create your account. Please check the form."));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthFrame
      description="A few details help us make ordering feel more like you."
      eyebrow="Make yourself at home"
      footer={<>Already have an account? <Link to="/login">Sign in <ArrowRight size={14} /></Link></>}
      title="Let’s get started."
    >
      <form className="auth-form auth-form-scroll" onSubmit={submit}>
        {error && <p className="form-error" role="alert">{error}</p>}
        <div className="form-grid-two">
          <label className="form-field" htmlFor="signup-name">
            <span>Name</span>
            <input autoComplete="name" id="signup-name" onChange={update("name")} required value={form.name} />
          </label>
          <label className="form-field" htmlFor="signup-email">
            <span>Email address</span>
            <input autoComplete="email" id="signup-email" onChange={update("email")} required type="email" value={form.email} />
          </label>
        </div>
        <PasswordField
          autoComplete="new-password"
          id="signup-password"
          label="Password (at least 8 characters)"
          onChange={update("password")}
          value={form.password}
        />
        <label className="form-field" htmlFor="signup-address">
          <span>Delivery address</span>
          <input autoComplete="street-address" id="signup-address" onChange={update("address")} required value={form.address} />
        </label>
        <div className="form-grid-two">
          <label className="form-field" htmlFor="signup-city">
            <span>City</span>
            <select autoComplete="address-level2" id="signup-city" onChange={update("city")} required value={form.city}>
              {SUPPORTED_CITIES.map((city) => <option key={city} value={city}>{city}</option>)}
            </select>
          </label>
          <label className="form-field" htmlFor="signup-diet">
            <span>Food preference</span>
            <select id="signup-diet" onChange={update("diet")} required value={form.diet}>
              <option value="veg">Vegetarian</option>
              <option value="jain">Jain</option>
              <option value="eggetarian">Eggetarian</option>
              <option value="nonveg">Non-vegetarian</option>
            </select>
          </label>
        </div>
        <label className="form-field" htmlFor="signup-allergens">
          <span>Allergens <span className="optional-label">optional, comma separated</span></span>
          <input id="signup-allergens" onChange={update("allergens")} placeholder="e.g. peanuts, sesame" value={form.allergens} />
        </label>
        <label className="form-field" htmlFor="signup-budget">
          <span>Default meal budget (₹)</span>
          <input id="signup-budget" min="1" onChange={update("budget")} required type="number" value={form.budget} />
        </label>
        <button className="button-primary auth-submit" disabled={submitting} type="submit">
          {submitting ? "Creating your account…" : "Create account"} <ArrowRight size={16} />
        </button>
      </form>
    </AuthFrame>
  );
}
