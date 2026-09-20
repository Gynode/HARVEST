/**
 * What a section shows when there is nothing in it.
 *
 * This interface has a lot of nothing: no chain is deployed, the treasury is
 * unfunded, and no proposal has ever been made. Saying so is better than filling
 * the space with sample figures, because a dashboard showing a funded treasury
 * only reads as a mockup to the person who wrote it — to anyone else it is a
 * claim about the world.
 */
const EmptyState = ({ children }) => (
  <div className="flex items-center justify-center py-12 px-4">
    <p className="text-sm text-gray-500 dark:text-gray-400 text-center max-w-md">
      {children}
    </p>
  </div>
)

export default EmptyState
