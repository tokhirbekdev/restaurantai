"use client";

import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { API, apiFetch } from "@/lib/api";

type PublicMenu = {
  restaurant: { id: number; name: string; description: string; logo_url: string };
  categories: { id: number; name: string; description: string }[];
  items: { id: number; category_id: number; name: string; description: string; price: number; currency: string; photo_url: string; available: boolean }[];
};

export default function CustomerMenuPage() {
  const { id } = useParams<{ id: string }>();
  const [menu, setMenu] = useState<PublicMenu | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    void apiFetch(`${API}/public/restaurants/${id}/menu`).then(async response => {
      if (!response.ok) throw new Error("This menu is unavailable.");
      setMenu(await response.json());
    }).catch(reason => setError(reason instanceof Error ? reason.message : "Could not load this menu."));
  }, [id]);

  if (error) return <main className="customer-menu-state"><h1>Menu unavailable</h1><p>{error}</p></main>;
  if (!menu) return <main className="customer-menu-state"><p>Loading menu…</p></main>;
  return <main className="customer-menu-page"><header className="customer-menu-header">{menu.restaurant.logo_url && <img src={menu.restaurant.logo_url} alt="" />}<span className="customer-menu-label">Restaurant menu</span><h1>{menu.restaurant.name}</h1><p>{menu.restaurant.description}</p><span className="customer-sample-note">Menu items and prices are supplied by the restaurant.</span></header><div className="customer-menu-categories">{menu.categories.map(category => <section key={category.id}><div className="customer-category-heading"><h2>{category.name}</h2>{category.description && <p>{category.description}</p>}</div><div className="customer-menu-items">{menu.items.filter(item => item.category_id === category.id).map(item => <article className="customer-menu-item" key={item.id}>{item.photo_url && <img src={item.photo_url} alt="" />}<div className="customer-item-copy"><h3>{item.name}</h3><p>{item.description}</p></div><strong>{new Intl.NumberFormat(undefined,{style:"currency",currency:item.currency}).format(item.price)}</strong></article>)}</div></section>)}{menu.items.length===0&&<p className="customer-menu-empty">This restaurant has not added available menu items yet.</p>}</div><footer className="customer-menu-footer">Menu preview · Prices and availability may change</footer></main>;
}
