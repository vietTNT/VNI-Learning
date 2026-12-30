import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import { describe, test, expect, vi } from "vitest";
import LevelSelect from "./LevelSelect";

const JAPANESE_LEVEL_VALUES = ["alphabet", "n5", "n4", "n3", "n2", "n1"];

describe("LevelSelect Component", () => {
  test("renders JLPT level select dropdown with all 6 options", () => {
    render(<LevelSelect value="n5" onChange={() => {}} />);

    // Combobox select element
    const combobox = screen.getByRole("combobox", { name: "Trình độ JLPT" });
    expect(combobox).toBeInTheDocument();
    expect(combobox).toHaveValue("n5");

    JAPANESE_LEVEL_VALUES.forEach((value) => {
      const optionElement = combobox.querySelector(`option[value="${value}"]`);
      expect(optionElement).toBeInTheDocument();
    });
  });

  test("triggers onChange when level select value is changed", () => {
    const handleChange = vi.fn();
    render(<LevelSelect value="n5" onChange={handleChange} />);

    const combobox = screen.getByRole("combobox", { name: "Trình độ JLPT" });
    fireEvent.change(combobox, { target: { value: "n2" } });

    expect(handleChange).toHaveBeenCalledWith("n2");
  });
});
