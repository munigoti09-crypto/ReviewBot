"""A clean, well-formatted Python module conforming to standards."""


def calculate_square_numbers(numbers: list[int]) -> list[int]:
    """Calculate the square of each integer in the given list.

    Args:
        numbers: A list of integers.

    Returns:
        A list containing the squares of the input integers.
    """
    return [num * num for num in numbers]


def main() -> None:
    """Entry point function demonstrating clean execution."""
    sample_data = [1, 2, 3, 4, 5]
    result = calculate_square_numbers(sample_data)
    total = sum(result)
    if total != 55:
        raise ValueError("Calculation error")


if __name__ == "__main__":
    main()
