import type { ContentCategory } from "@affilio/shared-types";
import { describe, expect, it } from "vitest";

import { productCategoryOptions } from "./product-categories";

const cat = (over: Partial<ContentCategory>): ContentCategory =>
  ({
    id: "x",
    parent_id: null,
    slug: "x",
    name: "x",
    facet: "product_category",
    depth: 1,
    path: "Product category / x",
    path_slugs: [],
    status: "active",
    ...over,
  }) as ContentCategory;

describe("productCategoryOptions", () => {
  it("lists product categories by path, without the root, the others left out", () => {
    const options = productCategoryOptions([
      cat({ id: "root", depth: 0, name: "Product category", path: "Product category" }),
      cat({ id: "pets", name: "Thú cưng", path: "Product category / Thú cưng" }),
      cat({
        id: "food",
        name: "Đồ ăn",
        depth: 2,
        path: "Product category / Thú cưng / Đồ ăn",
      }),
      cat({ id: "kitchen", name: "Nhà bếp", path: "Product category / Nhà bếp" }),
      cat({ id: "old", name: "Cũ", path: "Product category / Cũ", status: "archived" }),
      cat({ id: "owner", facet: "production_owner", name: "Hang", path: "Owner / Hang" }),
    ]);
    expect(options).toEqual([
      { id: "kitchen", label: "Nhà bếp" },
      { id: "pets", label: "Thú cưng" },
      { id: "food", label: "Thú cưng / Đồ ăn" },
    ]);
  });
});
