/** The three states every data page has: loading, error, nothing. */
export function Feedback({ loading, error, onRetry }: { loading: boolean; error: string | null; onRetry?: () => void }) {
  if (error) {
    return (
      <p role="alert" className="error">
        {error}{" "}
        {onRetry && (
          <button type="button" onClick={onRetry}>
            Try again
          </button>
        )}
      </p>
    );
  }
  if (loading) return <p className="muted">Loading...</p>;
  return null;
}