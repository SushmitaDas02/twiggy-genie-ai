import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import {
  addCartItem,
  clearCart as clearCartRequest,
  getCart,
  removeCartItem,
  updateCartItem,
} from "../services/cartService";
import { useAuth } from "./AuthContext";

const EMPTY_CART = {
  restaurant_id: null,
  restaurant_name: null,
  items: [],
  restaurant_groups: [],
  subtotal: 0,
};
const CartContext = createContext(null);

export function CartProvider({ children }) {
  const { token, user } = useAuth();
  const dietaryProfileKey = JSON.stringify([
    user?.diet || "",
    user?.allergens || [],
  ]);
  const [cart, setCart] = useState(EMPTY_CART);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const refreshCart = useCallback(async () => {
    if (!token) {
      setCart(EMPTY_CART);
      setError("");
      return EMPTY_CART;
    }
    setLoading(true);
    setError("");
    try {
      const current = await getCart();
      setCart(current);
      return current;
    } catch (requestError) {
      setError(requestError?.response?.data?.detail || "Your cart could not be loaded.");
      throw requestError;
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    let active = true;
    if (!token) {
      setCart(EMPTY_CART);
      setError("");
      return undefined;
    }
    setLoading(true);
    setError("");
    getCart()
      .then((current) => {
        if (active) setCart(current);
      })
      .catch((requestError) => {
        if (active) setError(requestError?.response?.data?.detail || "Your cart could not be loaded.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [token, dietaryProfileKey]);

  const addItem = useCallback(async (dishId, quantity = 1) => {
    const current = await addCartItem(dishId, quantity);
    setCart(current);
    return current;
  }, []);

  const changeQuantity = useCallback(async (dishId, quantity) => {
    const current = await updateCartItem(dishId, quantity);
    setCart(current);
    return current;
  }, []);

  const removeItem = useCallback(async (dishId) => {
    const current = await removeCartItem(dishId);
    setCart(current);
    return current;
  }, []);

  const emptyCart = useCallback(async () => {
    await clearCartRequest();
    setCart(EMPTY_CART);
  }, []);

  const value = useMemo(
    () => ({
      cart,
      loading,
      error,
      refreshCart,
      addItem,
      changeQuantity,
      removeItem,
      emptyCart,
    }),
    [cart, loading, error, refreshCart, addItem, changeQuantity, removeItem, emptyCart],
  );

  return <CartContext.Provider value={value}>{children}</CartContext.Provider>;
}

export function useCart() {
  const context = useContext(CartContext);
  if (!context) throw new Error("useCart must be used inside CartProvider.");
  return context;
}
