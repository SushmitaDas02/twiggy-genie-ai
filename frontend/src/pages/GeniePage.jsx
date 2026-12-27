import { useEffect, useRef, useState } from "react";
import {
  ArrowUp,
  Bot,
  CircleStop,
  Mic,
  MessageSquarePlus,
  ShieldCheck,
  Sparkles,
  Volume2,
  VolumeX,
} from "lucide-react";
import { useLocation } from "react-router-dom";

import { ErrorState } from "../components/Feedback";
import { LiveOrderProgress } from "../components/LiveOrderProgress";
import { MarkdownMessage } from "../components/MarkdownMessage";
import { OrderPreviewCard } from "../components/OrderPreviewCard";
import { TracePanel } from "../components/TracePanel";
import { useAuth } from "../contexts/AuthContext";
import { useCart } from "../contexts/CartContext";
import { useGenieConversation } from "../contexts/GenieContext";
import { useToast } from "../contexts/ToastContext";
import { useSpeechToText } from "../hooks/useSpeechToText";
import { getApiErrorMessage } from "../services/api";
import { sanitizePublicValue, streamChat } from "../services/chatService";

function newId() {
  return crypto.randomUUID();
}

function updateTrace(traces, trace) {
  const index = traces.findIndex((item) =>
    (trace.id && item.id === trace.id)
    || (trace.sequence != null && item.sequence === trace.sequence),
  );
  if (index < 0) return [...traces, trace];
  return traces.map((item, current) => current === index ? trace : item);
}

export function GeniePage() {
  const location = useLocation();
  const { token, user } = useAuth();
  const { refreshCart } = useCart();
  const {
    messages,
    setMessages,
    conversationId,
    setConversationId,
    resetConversation,
  } = useGenieConversation();
  const { showToast } = useToast();
  const [draft, setDraft] = useState(location.state?.draft || location.state?.suggestion || "");
  const [streaming, setStreaming] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [speechEnabled, setSpeechEnabled] = useState(false);
  const [pageError, setPageError] = useState("");
  const controllerRef = useRef(null);
  const inFlightRef = useRef(false);
  const mountedRef = useRef(false);
  const bottomRef = useRef(null);
  const inputRef = useRef(null);
  const assistantTextRef = useRef("");
  const cartRefreshRequestedRef = useRef(false);
  const speechOutputSupported = typeof window !== "undefined"
    && Boolean(window.speechSynthesis)
    && typeof window.SpeechSynthesisUtterance === "function";
  const {
    error: voiceError,
    listening,
    supported: speechSupported,
    toggleListening,
  } = useSpeechToText({
    draft,
    enabled: !streaming,
    onTranscript: setDraft,
  });

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (controllerRef.current) {
        setMessages((current) => current.map((item) =>
          item.status === "streaming"
            ? {
              ...item,
              content: item.content || "Response paused when you left Genie.",
              status: "cancelled",
              confirmationRequired: false,
              preview: null,
            }
            : item,
        ));
      }
      controllerRef.current?.abort();
    };
  }, [setMessages]);

  useEffect(() => {
    if (typeof bottomRef.current?.scrollIntoView === "function") {
      bottomRef.current.scrollIntoView({ behavior: "smooth", block: "end" });
    }
  }, [messages]);

  useEffect(() => {
    const suggestedDraft = location.state?.draft || location.state?.suggestion;
    if (suggestedDraft) setDraft(suggestedDraft);
  }, [location.key, location.state?.draft, location.state?.suggestion]);

  useEffect(() => () => {
    window.speechSynthesis?.cancel();
  }, []);

  async function sendMessage(rawMessage) {
    const message = rawMessage.trim();
    if (!message || inFlightRef.current || !token) return;

    const hasVisiblePendingPreview = messages.some((item) => item.confirmationRequired);
    inFlightRef.current = true;
    const controller = new AbortController();
    controllerRef.current = controller;
    const userMessage = { id: newId(), role: "user", content: message };
    const assistantId = newId();
    setMessages((current) => [
      ...current,
      userMessage,
      {
        id: assistantId,
        role: "assistant",
        content: "",
        traces: [],
        status: "streaming",
        preview: null,
        confirmationRequired: false,
      },
    ]);
    setDraft("");
    setStreaming(true);
    setPageError("");
    setConfirming(message === "Confirm order");
    assistantTextRef.current = "";
    cartRefreshRequestedRef.current = false;

    const updateAssistant = (transform) => {
      if (!mountedRef.current) return;
      setMessages((current) =>
        current.map((item) => item.id === assistantId ? transform(item) : item),
      );
    };

    try {
      await streamChat({
        message,
        conversationId,
        signal: controller.signal,
        onEvent: (event, untrustedData) => {
          const data = sanitizePublicValue(untrustedData);
          if (event === "message_start" && data.conversation_id && mountedRef.current) {
            setConversationId(data.conversation_id);
          } else if (event === "text" || event === "assistant_delta") {
            assistantTextRef.current += data.text || "";
            updateAssistant((item) => ({ ...item, content: item.content + (data.text || "") }));
          } else if (event === "tool_call") {
            updateAssistant((item) => ({
              ...item,
              traces: updateTrace(item.traces, {
                id: data.id,
                tool_name: data.name || data.tool_name,
                arguments: data.arguments || {},
                status: "running",
              }),
            }));
          } else if (event === "tool_result") {
            const result = data.result || data.trace?.result || {};
            const trace = data.trace || {
              id: data.id,
              tool_name: data.name,
              result,
              status: result.error ? "tool_error" : "success",
            };
            updateAssistant((item) => ({
              ...item,
              traces: updateTrace(item.traces, trace),
            }));
            if (mountedRef.current && !result.error && !cartRefreshRequestedRef.current && [
              "add_to_cart",
              "update_cart_item",
              "remove_cart_item",
              "clear_cart",
              "stage_order_preview",
            ].includes(data.name || trace.tool_name)) {
              cartRefreshRequestedRef.current = true;
              void refreshCart().catch((refreshError) => {
                if (mountedRef.current) {
                  setPageError(getApiErrorMessage(
                    refreshError,
                    "The cart changed, but its latest contents could not be loaded.",
                  ));
                }
              });
            }
          } else if (event === "checkout_preview") {
            updateAssistant((item) => ({
              ...item,
              preview: data.preview,
              confirmationRequired: true,
            }));
          } else if (event === "meta" || event === "message_complete") {
            if (data.conversation_id) setConversationId(data.conversation_id);
            if (data.confirmation_required && data.preview) {
              setMessages((current) => current.map((item) =>
                item.confirmationRequired
                  ? { ...item, preview: data.preview }
                  : item,
              ));
            } else if (!data.confirmation_required && data.order?.id) {
              setMessages((current) => current.map((item) =>
                item.confirmationRequired
                  ? { ...item, preview: null, confirmationRequired: false }
                  : item,
              ));
            }
            updateAssistant((item) => ({
              ...item,
              content: data.response ?? item.content,
              traces: data.tool_traces || item.traces,
              preview: data.confirmation_required
                ? (hasVisiblePendingPreview ? null : data.preview || item.preview)
                : null,
              confirmationRequired: Boolean(data.confirmation_required && !hasVisiblePendingPreview),
              status: "complete",
              order: data.order?.id ? data.order : null,
              orders: data.orders || null,
            }));
            if (
              !cartRefreshRequestedRef.current
              && (data.cart_action || data.cart || data.order?.id)
            ) {
              cartRefreshRequestedRef.current = true;
              void refreshCart().catch((refreshError) => {
                if (mountedRef.current) {
                  setPageError(getApiErrorMessage(
                    refreshError,
                    "The cart changed, but its latest contents could not be loaded.",
                  ));
                }
              });
            }
            if (speechEnabled && assistantTextRef.current.trim()) {
              window.speechSynthesis?.cancel();
              const utterance = new window.SpeechSynthesisUtterance(
                assistantTextRef.current.trim(),
              );
              utterance.lang = "en-IN";
              window.speechSynthesis?.speak(utterance);
            }
            if (data.error) setPageError(data.error);
          } else if (event === "error") {
            const messageText = data.message || "Genie couldn’t complete that request.";
            updateAssistant((item) => ({
              ...item,
              content: item.content || messageText,
              status: "error",
            }));
            setPageError(messageText);
          }
        },
      });
    } catch (requestError) {
      if (!mountedRef.current) return;
      if (requestError.name === "AbortError") {
        updateAssistant((item) => ({
          ...item,
          content: item.content || "Response stopped.",
          status: "cancelled",
          confirmationRequired: false,
          preview: null,
        }));
      } else {
        const messageText = getApiErrorMessage(requestError, "Genie couldn’t connect. Please try again.");
        updateAssistant((item) => ({
          ...item,
          content: item.content || messageText,
          status: "error",
        }));
        setPageError(messageText);
      }
    } finally {
      inFlightRef.current = false;
      controllerRef.current = null;
      if (mountedRef.current) {
        setStreaming(false);
        setConfirming(false);
      }
      if (mountedRef.current) inputRef.current?.focus();
    }
  }

  function startFreshConversation() {
    if (streaming) return;
    resetConversation();
    setPageError("");
    window.speechSynthesis?.cancel();
    showToast("Started a new conversation.");
  }

  function toggleSpeechOutput() {
    if (!speechOutputSupported) return;
    if (speechEnabled) window.speechSynthesis.cancel();
    setSpeechEnabled((enabled) => !enabled);
  }

  function submit(event) {
    event.preventDefault();
    void sendMessage(draft);
  }

  function handleKeyDown(event) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void sendMessage(draft);
    }
  }

  return (
    <div className="page-wrap genie-page">
      <header className="genie-header">
        <div className="genie-heading">
          <span className="genie-avatar"><Sparkles aria-hidden="true" size={19} /></span>
          <div>
            <p className="eyebrow">Your food companion</p>
            <h1>Genie <span className="online-indicator">Here to help</span></h1>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <span className="privacy-chip"><ShieldCheck size={14} /> Your choices stay yours</span>
          {speechOutputSupported && (
            <button
              aria-label={speechEnabled ? "Turn voice replies off" : "Turn voice replies on"}
              className="button-secondary icon-button"
              onClick={toggleSpeechOutput}
              title={speechEnabled ? "Voice replies on" : "Voice replies off"}
              type="button"
            >
              {speechEnabled ? <Volume2 size={16} /> : <VolumeX size={16} />}
            </button>
          )}
          <button
            aria-label="Start a new conversation"
            className="button-secondary icon-button"
            disabled={streaming}
            onClick={startFreshConversation}
            title="New conversation"
            type="button"
          >
            <MessageSquarePlus size={16} /><span className="hidden sm:inline">New chat</span>
          </button>
        </div>
      </header>

      <section aria-label="Chat with Genie" className="chat-surface">
        {messages.length === 0 ? (
          <div className="chat-welcome">
            <span className="welcome-orb"><Bot size={29} /></span>
            <p className="eyebrow">A helpful place to begin</p>
            <h2>What sounds good, {user?.name?.split(" ")[0] || "today"}?</h2>
            <p>Tell Genie what you’re in the mood for. You can refine your choices as you go.</p>
            <div className="suggestion-list">
              {[
                "Find vegetarian dinner nearby",
                "Show me a menu under ₹500",
                "Help me choose something not too spicy",
              ].map((suggestion) => (
                <button key={suggestion} onClick={() => void sendMessage(suggestion)} type="button">
                  {suggestion} <ArrowUp size={14} />
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="chat-thread">
            {messages.map((message) => (
              <article className={`chat-message chat-${message.role}`} key={message.id}>
                {message.role === "assistant" && (
                  <span className="message-avatar"><Sparkles size={14} /></span>
                )}
                <div className="message-column">
                  <div className={`message-bubble ${message.role === "user" ? "message-user-bubble" : "message-assistant-bubble"}`}>
                    {message.content ? (
                      message.role === "assistant" ? (
                        <MarkdownMessage content={message.content} />
                      ) : (
                        <p className="message-text whitespace-pre-wrap">{message.content}</p>
                      )
                    ) : (
                      <span className="typing-indicator" aria-label="Genie is thinking"><i /><i /><i /></span>
                    )}
                    {message.status === "streaming" && message.content && (
                      <span className="typing-indicator message-streaming" aria-label="Genie is responding">
                        <i /><i /><i />
                      </span>
                    )}
                    {message.status === "cancelled" && <span className="message-meta">Stopped</span>}
                  </div>
                  {message.role === "assistant" && (
                    <>
                      <TracePanel traces={message.traces} />
                      {message.preview && (
                        <OrderPreviewCard
                          confirming={confirming || streaming}
                          highValueAcknowledged={message.preview.high_value_acknowledged === true}
                          onAcknowledge={message.confirmationRequired
                            && message.preview.requires_high_value_confirmation
                            && !message.preview.high_value_acknowledged
                            ? () => void sendMessage("I acknowledge the high-value warning")
                            : undefined}
                          onConfirm={message.confirmationRequired
                            ? () => void sendMessage("Confirm order")
                            : undefined}
                          preview={message.preview}
                        />
                      )}
                      {message.order?.id && (
                        <div className="mt-3 space-y-2">
                          <p className="text-xs font-semibold text-ink">
                            Order #{String(message.order.id).slice(0, 8)}
                          </p>
                          <LiveOrderProgress initialOrder={message.order} />
                        </div>
                      )}
                    </>
                  )}
                </div>
              </article>
            ))}
            <div ref={bottomRef} />
          </div>
        )}
      </section>

      {pageError && <div className="mt-3"><ErrorState compact message={pageError} /></div>}

      <form aria-label="Message Genie" className="chat-composer" onSubmit={submit}>
        <label className="sr-only" htmlFor="genie-message">Message Genie</label>
        <textarea
          disabled={streaming}
          id="genie-message"
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="Type a message..."
          ref={inputRef}
          rows={1}
          value={draft}
        />
        {speechSupported && (
          <button
            aria-label={listening ? "Stop listening" : "Start voice input"}
            className={`composer-mic ${listening ? "composer-mic-listening" : ""}`}
            disabled={streaming}
            onClick={toggleListening}
            title={listening ? "Stop listening" : "Start voice input"}
            type="button"
          >
            {listening ? <CircleStop size={19} /> : <Mic size={19} />}
          </button>
        )}
        {streaming ? (
          <button
            aria-label="Stop response"
            className="composer-stop"
            onClick={() => controllerRef.current?.abort()}
            type="button"
          ><CircleStop size={19} /></button>
        ) : (
          <button aria-label="Send message" className="composer-send" disabled={!draft.trim()} type="submit">
            <ArrowUp size={19} />
          </button>
        )}
      </form>
      {voiceError && (
        <p className="voice-input-error" role="status">{voiceError}</p>
      )}
      <p className="chat-footnote">Genie uses restaurant and menu information from the backend. Please verify allergens with the restaurant.</p>
    </div>
  );
}
