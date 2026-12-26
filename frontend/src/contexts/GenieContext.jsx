import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";

import { useAuth } from "./AuthContext";

const EMPTY_CONVERSATION = {
  messages: [],
  conversationId: null,
};
const GenieContext = createContext(null);

export function GenieProvider({ children }) {
  const { token, user } = useAuth();
  const [conversations, setConversations] = useState({});
  const conversation = user?.id
    ? conversations[user.id] || EMPTY_CONVERSATION
    : EMPTY_CONVERSATION;

  useEffect(() => {
    if (!token) setConversations({});
  }, [token]);

  const updateConversation = useCallback((update) => {
    if (!user?.id) return;
    setConversations((current) => {
      const previous = current[user.id] || EMPTY_CONVERSATION;
      const next = typeof update === "function" ? update(previous) : update;
      return { ...current, [user.id]: next };
    });
  }, [user?.id]);

  const setMessages = useCallback((update) => {
    updateConversation((current) => ({
      ...current,
      messages: typeof update === "function" ? update(current.messages) : update,
    }));
  }, [updateConversation]);

  const setConversationId = useCallback((conversationId) => {
    updateConversation((current) => ({ ...current, conversationId }));
  }, [updateConversation]);

  const resetConversation = useCallback(() => {
    updateConversation(EMPTY_CONVERSATION);
  }, [updateConversation]);

  const value = useMemo(
    () => ({
      messages: conversation.messages,
      conversationId: conversation.conversationId,
      setMessages,
      setConversationId,
      resetConversation,
    }),
    [
      conversation,
      setMessages,
      setConversationId,
      resetConversation,
    ],
  );

  return <GenieContext.Provider value={value}>{children}</GenieContext.Provider>;
}

export function useGenieConversation() {
  const context = useContext(GenieContext);
  if (!context) {
    throw new Error("useGenieConversation must be used inside GenieProvider.");
  }
  return context;
}
