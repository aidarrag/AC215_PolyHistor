# Mock-up and app skeleton

Here we show the Milestone 1 wireframes with an explanation of what Milestone 2 accomplishes:

**MS1 wireframes** (from the MS1 proposal):

![Wireframe 1: the curator explores topics and the paintings connected to them](mockup/wireframe1.jpg)

![Wireframe 2: the curator swaps paintings in and out of an exhibit](mockup/wireframe2.jpg)

![Project outline from MS1](mockup/project_outline.jpg)

**MS2 app skeleton:** `services/frontend` is a static page served by nginx at http://localhost:3000. A brief typed in by the user goes to `POST /search` on the API (`services/api`), and the matching paintings come back as cards with images, limited to AIC for the current data version (`GET /images/...`). This is the first page of the wireframe showing text and image retrieval over `data-v1`.

**Changes from the MS1 design:**

- The topic graph and sub-agents of wireframe 1 will be deferred to a later milestone; MS2 stops at the first retrieval step so the search quality can be judged on its own before an agent plans several searches.
- Images are served by the API from the versioned dataset rather than linked from artic.edu, because AIC's image server refuses requests embedded in other sites. This will become even more important when we expand our dataset to images that are not offered by AIC (which is the overwhelming majority, around 102k)
- The exhibit-swapping flow of wireframe 2 (preference pairs) depends on saved exhibits and user accounts, which need the agent layer and a database first.
